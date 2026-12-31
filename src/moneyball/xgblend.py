"""Mistura gols sem pênalti com npxG no score.

Os gols de uma temporada têm muita sorte: no data.json de 30/12/2026, o npxG de t prevê os gols
sem pênalti de t+1 melhor que os próprios gols (correlação 0,75 contra 0,68; 792 jogadores com
900+ min nas duas temporadas). A mistura (1 − α)·gols + α·npxG entra só no valor tratado
(percentil e score); a tabela continua mostrando os gols reais.

α sai da grade 0; 0,05; …; 1 pelo menor erro quadrático ao prever o G+A/90 de t+1, o mesmo
critério de previsão da temporada seguinte usado em weights.py e level.py. Sem pares suficientes,
α fica 0 (gols crus). goals_xg_share_fixed ≥ 0 fixa α à mão.
"""
from __future__ import annotations

import json
import logging

import psycopg

log = logging.getLogger(__name__)

ALPHAS = tuple(i / 20 for i in range(21))
MIN_PAIRS = 80
CHANGE = 0.025          # mudança de α que justifica recalcular o mart


def _setting(conn: psycopg.Connection, key: str, default: float) -> float:
    row = conn.execute("SELECT value FROM etl.setting WHERE key = %s", (key,)).fetchone()
    return float(row[0]) if row else default


def pick_alpha(pairs: list[tuple[float, float, float, float]]) -> tuple[float, dict]:
    """pairs: (gols/90 em t, npxG/90 em t, G+A/90 em t, G+A/90 em t+1). Devolve (α, resumo)."""
    if len(pairs) < MIN_PAIRS:
        return 0.0, {"pares": len(pairs), "motivo": "poucos pares"}
    best = None
    grid = []
    for a in ALPHAS:
        err = 0.0
        for g, xg, ga, nxt in pairs:
            pred = ga - g + (1.0 - a) * g + a * xg
            err += (pred - nxt) ** 2
        mse = err / len(pairs)
        grid.append((a, round(mse, 6)))
        if best is None or mse < best[0] - 1e-15:
            best = (mse, a)
    mse0 = next(m for a, m in grid if a == 0.0)
    return best[1], {"pares": len(pairs), "mse": round(best[0], 6), "mse_gols": mse0,
                     "ganho_mse_pct": round(100 * (mse0 - best[0]) / mse0, 2) if mse0 else 0.0,
                     "grade": grid}


def _pairs(conn: psycopg.Connection) -> list[tuple[float, float, float, float]]:
    rows = conn.execute(
        """WITH m AS (
             SELECT player_id, competition_id, season, minutes,
                    max(value) FILTER (WHERE metric = 'np_goals90') AS g,
                    max(value) FILTER (WHERE metric = 'npxg90') AS xg,
                    max(value) FILTER (WHERE metric = 'ga90') AS ga
             FROM mart.player_metric
             WHERE minutes >= 900 AND position_group NOT IN ('gk', 'GK')
             GROUP BY 1, 2, 3, 4)
           SELECT a.g::float, a.xg::float, a.ga::float, b.ga::float
           FROM m a JOIN m b ON b.player_id = a.player_id AND b.season = a.season + 1
           WHERE a.g IS NOT NULL AND a.xg IS NOT NULL AND a.ga IS NOT NULL AND b.ga IS NOT NULL"""
    ).fetchall()
    return [(float(g), float(xg), float(ga), float(nxt)) for g, xg, ga, nxt in rows]


def fit_xg_share(conn: psycopg.Connection) -> dict:
    """Escolhe α e grava etl.setting goals_xg_share. Devolve {share, changed, ...}."""
    old = _setting(conn, "goals_xg_share", 0.0)
    fixed = _setting(conn, "goals_xg_share_fixed", -1.0)
    if fixed >= 0:
        alpha, info = min(1.0, fixed), {"fixo": True, "pares": 0}
    else:
        alpha, info = pick_alpha(_pairs(conn))
    changed = abs(alpha - old) > CHANGE
    with conn.transaction():
        conn.execute("""INSERT INTO etl.setting (key, value, note) VALUES ('goals_xg_share', %s,
                        'peso do npxG na mistura com gols sem pênalti no score (0 = só gols), medido em xgblend.py')
                        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value""", (str(round(alpha, 3)),))
        conn.execute("""INSERT INTO etl.setting (key, value, note) VALUES ('goals_xg_fit', %s,
                        'validação da mistura gols/npxG contra o G+A da temporada seguinte')
                        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value""",
                     (json.dumps({"alpha": alpha, **{k: v for k, v in info.items() if k != "grade"},
                                  "grade": info.get("grade")}, ensure_ascii=False),))
    log.info("mistura gols/npxG: α=%s %s", alpha, info.get("pares"))
    return {"share": alpha, "changed": changed, **info}

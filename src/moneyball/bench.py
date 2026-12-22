"""Quanto a produção por 90 rende a mais quando o jogador entra do banco.

Fim de jogo é mais aberto, o adversário está cansado e os acréscimos não entram nos minutos jogados: o mesmo
jogador finaliza, dribla e comete faltas bem mais por 90 minutos quando sai do banco. Quem jogou pouco quase
sempre entrou do banco, então sem correção ganhava percentil alto à toa.

Medição (padronização indireta), por métrica: para cada jogador-temporada com pelo menos SUB_MIN minutos
saindo do banco e START_MIN minutos em jogos que começou e jogou 60+ minutos, compara o que ele fez saindo do
banco com o que faria no ritmo dele como titular:

    fator = Σ produção saindo do banco ÷ Σ (minutos saindo do banco × produção por minuto como titular)

O fator vai para mart.metric_bench_factor; mart.player_metric divide o valor tratado por
1 + (fator − 1) × parte dos minutos do jogador que foram saindo do banco.
"""
from __future__ import annotations

import logging

import psycopg

log = logging.getLogger(__name__)

SUB_MIN = 90
START_MIN = 450
MIN_PLAYERS = 100
BOUNDS = (0.8, 2.0)

EXPR = {
    "goals90": "coalesce(goals, 0)", "np_goals90": "coalesce(goals, 0) - coalesce(pen_scored, 0)",
    "assists90": "coalesce(assists, 0)", "ga90": "coalesce(goals, 0) + coalesce(assists, 0)",
    "shots90": "coalesce(shots, 0)", "shots_on90": "coalesce(shots_on, 0)",
    "key_passes90": "coalesce(key_passes, 0)", "passes90": "coalesce(passes, 0)",
    "tackles90": "coalesce(tackles, 0)", "interceptions90": "coalesce(interceptions, 0)",
    "blocks90": "coalesce(blocks, 0)", "recoveries90": "coalesce(tackles, 0) + coalesce(interceptions, 0)",
    "duels_won90": "coalesce(duels_won, 0)", "dribbles90": "coalesce(dribbles_won, 0)",
    "fouls_drawn90": "coalesce(fouls_drawn, 0)", "fouls_committed90": "coalesce(fouls_committed, 0)",
    "cards90": "coalesce(yellow, 0) + 2 * coalesce(red, 0)",
}


def fit_bench(conn: psycopg.Connection) -> dict:
    """Mede o fator de cada métrica e grava. Devolve {"changed": bool, "factors": {...}}."""
    sums = ", ".join(f"sum({e}) FILTER (WHERE sub)::float8 AS s_{m}, sum({e}) FILTER (WHERE NOT sub)::float8 AS t_{m}"
                     for m, e in EXPR.items())
    rows = conn.execute(
        f"""WITH t AS (
              SELECT f.competition_id, f.season, ms.substitute AS sub, ms.*
              FROM core.player_match_stats ms
              JOIN core.fixture f USING (fixture_id)
              JOIN mart.player_group g ON g.player_id = ms.player_id AND g.competition_id = f.competition_id
                                      AND g.season = f.season
              WHERE ms.minutes > 0 AND (ms.substitute OR ms.minutes >= 60) AND g.position_group NOT IN ('gk', 'GK')),
            ps AS (
              SELECT player_id, competition_id, season,
                     sum(minutes) FILTER (WHERE sub)::float8 AS sub_min, sum(minutes) FILTER (WHERE NOT sub)::float8 AS start_min,
                     {sums}
              FROM t GROUP BY 1, 2, 3)
            SELECT * FROM ps WHERE sub_min >= %s AND start_min >= %s""", (SUB_MIN, START_MIN)).fetchall()
    if len(rows) < MIN_PLAYERS:
        log.info("banco: %s jogadores com minutos de titular e de reserva, pouco para medir", len(rows))
        return {"changed": False, "factors": {}}
    factors = {}
    sub_total = sum(r[3] for r in rows)
    for k, m in enumerate(EXPR):
        observed = expected = 0.0
        for r in rows:
            sub_min, start_min, s, t = r[3], r[4], r[5 + 2 * k], r[6 + 2 * k]
            observed += s or 0
            expected += sub_min * (t or 0) / start_min
        if expected > 0:
            factors[m] = round(min(BOUNDS[1], max(BOUNDS[0], observed / expected)), 3)
    old = dict(conn.execute("SELECT metric, factor::float FROM mart.metric_bench_factor").fetchall())
    changed = set(old) != set(factors) or any(abs(old[m] - f) > 0.01 for m, f in factors.items())
    if changed:
        with conn.transaction():
            conn.execute("DELETE FROM mart.metric_bench_factor")
            for m, f in factors.items():
                conn.execute("""INSERT INTO mart.metric_bench_factor (metric, factor, players, sub_minutes)
                                VALUES (%s, %s, %s, %s)""", (m, f, len(rows), int(sub_total)))
    log.info("banco: fator por métrica (%s jogadores): %s", len(rows), factors)
    return {"changed": changed, "factors": factors}

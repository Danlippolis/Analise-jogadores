"""Função de cada jogador na temporada (volante, ponta, lateral...), gravada em core.player_role_auto.

1. Escalação: com pelo menos `role_min_starts` jogos como titular com casa no desenho, a função é a que ele
   mais fez (share = fração desses jogos nela).
2. Estatística: para quem tem menos jogos como titular e pelo menos `role_stats_min_minutes` minutos, a função
   do centroide mais próximo. Os centroides saem dos jogadores do passo 1 (números por 90 minutos padronizados);
   a escolha fica restrita às funções compatíveis com o setor que a API dá (defensor não vira ponta).
Goleiro é sempre goleiro. O que foi marcado à mão em core.player_role continua valendo por cima disto.
"""
from __future__ import annotations

import logging
import math
from collections import Counter

import psycopg
from psycopg.types.json import Jsonb

from .transform import PROFILES

log = logging.getLogger(__name__)

# números por 90 minutos que separam as funções de linha
FEATURES = ("tackles", "interceptions", "blocks", "duels_won", "duels_total", "dribbles_success", "dribbled_past",
            "passes_key", "passes_total", "shots_total", "goals", "assists", "fouls_drawn", "fouls_committed")
ALLOWED = {"Defender": ("cb", "fb"), "Midfielder": ("dm", "b2b", "am", "w", "fb"), "Attacker": ("w", "st", "am")}
FIELD = tuple(p for p in PROFILES if p != "gk")
MIN_CENTROID = 3        # jogadores mínimos para uma função ter centroide
CENTROID_MINUTES = 270  # só quem jogou isso entra na média e no desvio (números menos ruidosos)


def _setting(conn: psycopg.Connection, key: str, default: int) -> int:
    row = conn.execute("SELECT value FROM etl.setting WHERE key = %s", (key,)).fetchone()
    return int(row[0]) if row else default


def pick(counts: dict[str, int]) -> tuple[str, float]:
    """Função mais frequente (empate: a primeira na ordem de PROFILES) e a fração dela."""
    total = sum(counts.values())
    best = max(counts, key=lambda r: (counts[r], -PROFILES.index(r)))
    return best, counts[best] / total


def nearest(vec: list[float], centroids: dict[str, list[float]], allowed: tuple[str, ...]) -> str | None:
    cands = [r for r in allowed if r in centroids]
    if not cands:
        return None
    return min(cands, key=lambda r: sum((a - b) ** 2 for a, b in zip(vec, centroids[r])))


def classify(conn: psycopg.Connection, season: int) -> dict:
    min_starts = _setting(conn, "role_min_starts", 5)
    min_minutes = _setting(conn, "role_stats_min_minutes", 90)

    starts: dict[int, Counter] = {}
    for pid, role, n in conn.execute(
            """SELECT fl.player_id, fl.slot_role, count(*) FROM core.fixture_lineup fl
               JOIN core.fixture f USING (fixture_id)
               WHERE f.season = %s AND fl.starter AND fl.slot_role IS NOT NULL
               GROUP BY 1, 2""", (season,)):
        starts.setdefault(pid, Counter())[role] = n

    stats = {}
    cols = ", ".join(f"sum({c})::float" for c in FEATURES)
    for pid, pos, minutes, *vals in conn.execute(
            f"""SELECT player_id, (array_agg(position ORDER BY minutes DESC NULLS LAST))[1], sum(minutes), {cols}
                FROM core.player_season_stats WHERE season = %s AND source = 'api_football'
                GROUP BY player_id""", (season,)):
        stats[pid] = (pos, minutes or 0, [(v or 0.0) * 90 / minutes if minutes else 0.0 for v in vals])

    out: dict[int, dict] = {}
    for pid, c in starts.items():
        if sum(c.values()) >= min_starts:
            role, share = pick(c)
            out[pid] = {"profile": role, "source": "lineup", "starts": sum(c.values()), "share": round(share, 3),
                        "detail": dict(c)}

    # padroniza cada número entre os jogadores de linha com minutos suficientes
    base = [v for pos, m, v in stats.values() if pos != "Goalkeeper" and m >= CENTROID_MINUTES]
    if base:
        mean = [sum(col) / len(base) for col in zip(*base)]
        sd = [math.sqrt(sum((x - mu) ** 2 for x in col) / len(base)) or 1.0 for col, mu in zip(zip(*base), mean)]
    else:
        mean, sd = [0.0] * len(FEATURES), [1.0] * len(FEATURES)
    z = lambda v: [(x - mu) / s for x, mu, s in zip(v, mean, sd)]  # noqa: E731

    groups: dict[str, list[list[float]]] = {}
    for pid, info in out.items():
        st = stats.get(pid)
        if st and info["profile"] != "gk" and st[1] >= CENTROID_MINUTES:
            groups.setdefault(info["profile"], []).append(z(st[2]))
    centroids = {r: [sum(col) / len(vs) for col in zip(*vs)] for r, vs in groups.items() if len(vs) >= MIN_CENTROID}

    # empate na escalação (ex.: 7 jogos de volante e 7 de meia ofensivo): decide o perfil estatístico
    for pid, info in out.items():
        c, st = Counter(info["detail"]), stats.get(pid)
        top = max(c.values())
        tied = tuple(r for r in PROFILES if c.get(r) == top)
        if len(tied) > 1 and st:
            role = nearest(z(st[2]), centroids, tied)
            if role:
                info["profile"] = role

    for pid, (pos, minutes, vec) in stats.items():
        if pid in out or minutes < min_minutes:
            continue
        c = starts.get(pid, Counter())
        role = "gk" if pos == "Goalkeeper" else nearest(z(vec), centroids, ALLOWED.get(pos, FIELD))
        if role:
            out[pid] = {"profile": role, "source": "stats", "starts": sum(c.values()), "share": None,
                        "detail": dict(c) or None}

    with conn.transaction():
        conn.execute("DELETE FROM core.player_role_auto WHERE season = %s", (season,))
        with conn.cursor() as cur:
            cur.executemany(
                """INSERT INTO core.player_role_auto (player_id, season, profile, source, starts, share, detail)
                   VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                [(pid, season, r["profile"], r["source"], r["starts"], r["share"],
                  Jsonb(r["detail"]) if r["detail"] else None) for pid, r in out.items()])
    res = Counter(r["source"] for r in out.values())
    summary = {"season": season, "lineup": res["lineup"], "stats": res["stats"], "centroids": sorted(centroids)}
    log.info("funções %s", summary)
    return summary

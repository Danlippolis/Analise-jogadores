"""Jogos de copa nacional como evidência extra do nível do jogador (level.py). Não mexem no score da temporada, no
ranking, nas réguas, nos pesos nem na função: tudo isso sai só das ligas.

1. Só contam jogos em que o time do jogador e o adversário estão numa liga carregada naquela temporada: contra os
   outros não dá para saber o quanto o jogo exigiu.
2. Em cada métrica do score, a copa entra junto com a temporada, antes da puxada para a média (blocks.Scorer.pooled):
   poucos jogos mexem pouco, e o jogador não é puxado para a média só porque a amostra da copa é pequena.
3. A força do adversário é a dele na própria liga, trazida para a liga do jogador pela distância entre as duas ligas,
   medida nos jogos de copa entre elas. O efeito dela no rendimento é medido no mesmo jogador (contra times acima ×
   abaixo da média), porque comparar jogadores diferentes mistura o efeito com o de jogar em time forte.
4. O peso do minuto de copa (0 a 1 minuto de liga) é o que melhor prevê a temporada seguinte; só é ligado se também
   ganhar fora da amostra (pick_weight).
"""
from __future__ import annotations

import logging
import math
from collections import defaultdict

import psycopg

from .blocks import Scorer, empty, group, rows

log = logging.getLogger(__name__)
WEIGHTS = (0.0, 0.25, 0.5, 0.75, 1.0)
GAP_MIN = 20          # jogos entre duas ligas para medir a distância entre elas
HALF_MIN = 450        # minutos em cada grupo (contra fortes, contra fracos) para medir o efeito do adversário
MIN_FOLDS = 3         # temporadas-alvo para testar o peso fora da amostra


def slope_within(sc: Scorer, groups: dict) -> tuple[float, float, int]:
    """Quanto o σ do mesmo jogador muda por desvio-padrão de força do adversário: (inclinação, erro-padrão, jogadores)."""
    pts = []
    for key, g in groups.items():
        a, b = g.get("forte"), g.get("fraco")
        if not a or not b or a["min"] < HALF_MIN or b["min"] < HALF_MIN:
            continue
        sa, sb = sc.raw(key, a, b), sc.raw(key, b, a)
        if sa is None or sb is None:
            continue
        pts.append((sa - sb, a["z"] / a["min"] - b["z"] / b["min"], 1 / (1 / a["min"] + 1 / b["min"])))
    sxx = sum(w * dz * dz for _, dz, w in pts)
    if len(pts) < 100 or not sxx:
        return 0.0, 0.0, len(pts)
    slope = sum(w * ds * dz for ds, dz, w in pts) / sxx
    se = math.sqrt(sum((w * dz * (ds - slope * dz)) ** 2 for ds, dz, w in pts)) / sxx
    return slope, se, len(pts)


def league_gaps(fixtures: list[tuple], league: dict, rating: dict) -> dict[tuple[int, int], tuple[float, int]]:
    """{(liga a, liga b): (gols por jogo que um time médio de a faz a mais que um médio de b, jogos)}, pelos jogos de copa
    entre as duas, descontada a força de cada time na própria liga. fixtures: (temporada, mandante, visitante, gols, gols)."""
    acc = defaultdict(list)
    for season, h, a, hg, ag in fixtures:
        ch, ca = league.get((h, season)), league.get((a, season))
        if ch is None or ca is None or ch == ca:
            continue
        d = (hg - ag) - (rating[(h, ch, season)] - rating[(a, ca, season)])
        acc[(ch, ca)].append(d)
        acc[(ca, ch)].append(-d)
    return {k: (sum(v) / len(v), len(v)) for k, v in acc.items() if len(v) >= GAP_MIN}


def evidence(conn: psycopg.Connection, strength: dict, rating: dict, spread: dict) -> tuple[dict, dict]:
    """({(jogador, liga, temporada): {"min", "n", "dd", "delta": {peso: Δσ}}}, resumo). strength, rating e spread vêm de
    level.team_strength: força em z, em gols por jogo e o desvio da liga."""
    fixtures = conn.execute(
        """SELECT f.season, f.home_team_id, f.away_team_id, f.home_goals, f.away_goals
           FROM core.fixture f JOIN core.competition c USING (competition_id)
           WHERE c.kind = 'Cup' AND f.status IN ('FT', 'AET', 'PEN') AND f.home_goals IS NOT NULL""").fetchall()
    if not fixtures:
        return {}, {"jogos": 0}
    league = {(t, s): c for t, c, s in strength}
    gaps = league_gaps(fixtures, league, rating)
    sc = Scorer(conn)

    def force(opp: int, comp: int, season: int) -> float | None:
        """Força do adversário em desvios da liga do jogador."""
        co = league.get((opp, season))
        if co is None:
            return None
        if co == comp:
            return strength[(opp, co, season)]
        if (comp, co) not in gaps:
            return None           # ligas sem jogos suficientes entre si: sem medida, o jogo não conta
        return (rating[(opp, co, season)] - gaps[(comp, co)][0]) / spread[(comp, season)]

    acc: dict = {}
    seen, counted = set(), set()
    for r in rows(conn, cup=True):
        seen.add(r["fixture_id"])
        comp = league.get((r["team_id"], r["season"]))
        key = (r["player_id"], comp, r["season"])
        if comp is None or key not in sc.base:
            continue
        z = force(r["opp"], comp, r["season"])
        if z is None:
            continue
        counted.add(r["fixture_id"])
        sc.add(acc.setdefault(key, empty()), sc.base[key][0], r, z)

    def side(r: dict):
        z = strength.get((r["opp"], r["competition_id"], r["season"]))
        return () if z is None else (("forte" if z > 0 else "fraco", z),)
    slope, se, n = slope_within(sc, group(sc, rows(conn, cup=False), side))
    beta = min(0.0, slope)
    out = {}
    for key, a in acc.items():
        s0 = sc.sigma(key)
        if s0 is None:
            continue
        mins, dd = sc.base[key][1], a["z"] / a["min"]
        delta = {0.0: 0.0}
        for w in WEIGHTS[1:]:
            part = w * a["min"] / (mins + w * a["min"])
            delta[w] = sc.pooled(key, a, w) - s0 - beta * part * dd
        out[key] = {"min": a["min"], "n": a["n"], "dd": dd, "base_min": mins, "delta": delta}
    info = {"jogos": len(fixtures), "com_estatistica": len(seen), "contam": len(counted), "jogadores": len(out),
            "adversario": round(slope, 3), "adversario_erro": round(se, 3), "adversario_n": n,
            "distancia_ligas": {f"{a}-{b}": [round(g, 2), m] for (a, b), (g, m) in gaps.items() if g >= 0}}
    log.info("copa: %s", info)
    return out, info


def pick_weight(err: dict[float, dict[int, float]]) -> tuple[float, dict]:
    """err[peso][temporada-alvo] = erro quadrático somado. O peso de menor erro só vale se, escolhido sem cada
    temporada e medido nela, o ganho somado for positivo e aparecer em mais da metade das temporadas."""
    seasons = sorted(err[0.0])
    best = min(err, key=lambda w: (sum(err[w].values()), w))
    gains = {}
    for s in seasons:
        w = min(err, key=lambda w: (sum(e for t, e in err[w].items() if t != s), w))
        gains[s] = err[0.0][s] - err[w][s]
    ok = (best > 0 and len(seasons) >= MIN_FOLDS and sum(gains.values()) > 0
          and sum(g > 0 for g in gains.values()) * 2 > len(seasons))
    base = sum(err[0.0].values())
    pct = lambda v: round(100 * v / base, 2) if base else None
    return (best if ok else 0.0), {
        "melhor": best, "ligado": ok, "ganho_pct": {str(w): pct(base - sum(e.values())) for w, e in err.items()},
        "ganho_fora_pct": pct(sum(gains.values())),
        "ganho_por_temporada_pct": {str(s): round(100 * g / err[0.0][s], 2) if err[0.0][s] else 0.0 for s, g in gains.items()}}

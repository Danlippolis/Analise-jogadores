"""Jogos grandes valem mais no score? Só avalia: não grava nada no mart nem muda número nenhum.

Duas definições de jogo grande, só nas ligas:
  topo     o adversário terminou no terço de cima da tabela;
  direto   o time do jogador também terminou nele (confronto direto).

Duas perguntas, porque um peso maior só se justifica se pelo menos uma tiver resposta sim:
1. Existe jogador de jogo grande? A diferença de rendimento do jogador (jogos grandes menos os outros) numa temporada
   se repete na seguinte. Perto de 0, é sorte.
2. Dar a esses jogos peso 0,5, 1,5, 2 ou 3 na temporada prevê melhor o score da temporada seguinte do que peso 1? O erro
   é medido na temporada que ficou fora do ajuste. O efeito da força do adversário (cup.slope_within) é descontado, para
   o jogador não perder pontos só porque o jogo é mais difícil.
"""
from __future__ import annotations

import logging
from collections import defaultdict

import psycopg

from . import cup, level
from .blocks import Scorer, group, rows
from .predict import pearson

log = logging.getLogger(__name__)
WEIGHTS = (0.5, 1.0, 1.5, 2.0, 3.0)
SIDE_MIN = 450          # minutos em jogos grandes e nos outros para comparar os dois
NEXT_MIN = 900          # minutos na temporada seguinte (o alvo)


def top_third(conn: psycopg.Connection) -> set[tuple[int, int, int]]:
    by = defaultdict(list)
    for team, comp, season, ppg, gd in conn.execute(
            """SELECT team_id, competition_id, season, points::float / games, gd_per_game::float
               FROM mart.team_season_result JOIN core.competition c USING (competition_id)
               WHERE games > 0 AND c.kind IS DISTINCT FROM 'Cup'"""):
        by[(comp, season)].append((ppg, gd, team))
    return {(t, *cs) for cs, v in by.items() for _, _, t in sorted(v, reverse=True)[:max(1, len(v) // 3)]}


def loso(data: list[tuple[int, float, float, float]]) -> dict[int, float]:
    """Regressão y ~ x com peso, deixando uma temporada de fora: {temporada: erro quadrático somado}.
    data: (temporada-alvo, x, y, peso)."""
    out = {}
    for s in sorted({d[0] for d in data}):
        tr = [d for d in data if d[0] != s]
        sw = sum(d[3] for d in tr)
        if len(tr) < 30 or not sw:
            continue
        mx, my = sum(d[1] * d[3] for d in tr) / sw, sum(d[2] * d[3] for d in tr) / sw
        sxx = sum(d[3] * (d[1] - mx) ** 2 for d in tr)
        b = sum(d[3] * (d[1] - mx) * (d[2] - my) for d in tr) / sxx if sxx else 0.0
        out[s] = sum(w * (y - my - b * (x - mx)) ** 2 for t, x, y, w in data if t == s)
    return out


def evaluate(conn: psycopg.Connection) -> dict:
    strength, _, _ = level.team_strength(conn)
    top = top_third(conn)
    sc = Scorer(conn)

    def labels(r: dict):
        z = strength.get((r["opp"], r["competition_id"], r["season"]))
        if z is None:
            return []
        cs = (r["competition_id"], r["season"])
        hard = (r["opp"], *cs) in top
        both = hard and (r["team_id"], *cs) in top
        return [("forte" if z > 0 else "fraco", z), ("topo" if hard else "topo_outros", z),
                ("direto" if both else "direto_outros", z)]
    groups = group(sc, rows(conn, cup=False), labels)
    slope, se, _ = cup.slope_within(sc, groups)
    beta = min(0.0, slope)
    base = {k: sc.sigma(k) for k in sc.base}
    res = {"adversario": round(slope, 3), "adversario_erro": round(se, 3)}
    for name in ("topo", "direto"):
        diff, data = {}, {w: [] for w in WEIGHTS}
        for key, g in groups.items():
            big, rest = g.get(name), g.get(name + "_outros")
            if not big or not rest or base[key] is None:
                continue
            if big["min"] >= SIDE_MIN and rest["min"] >= SIDE_MIN:
                a, b = sc.raw(key, big, rest), sc.raw(key, rest, big)
                if a is not None and b is not None:
                    diff[key] = a - b - beta * (big["z"] / big["min"] - rest["z"] / rest["min"])
            pid, comp, season = key
            nxt = (pid, comp, season + 1)
            if base.get(nxt) is None or sc.base[nxt][1] < NEXT_MIN or sc.base[nxt][0] != sc.base[key][0]:
                continue
            mins = big["min"] + rest["min"]
            gap = big["z"] / big["min"] - (big["z"] + rest["z"]) / mins
            for w in WEIGHTS:
                part = (w - 1) * big["min"] / (mins + (w - 1) * big["min"])
                x = sc.pooled(key, big, w - 1) if w != 1 else base[key]
                data[w].append((season + 1, x - beta * part * gap, base[nxt], sc.base[nxt][1]))
        pairs = [(d, diff[(p, c, s + 1)]) for (p, c, s), d in diff.items() if (p, c, s + 1) in diff]
        err = {w: loso(d) for w, d in data.items()}
        tot = sum(err[1.0].values())
        r = pearson([a for a, _ in pairs], [b for _, b in pairs])
        res[name] = {
            "jogadores_temporada": len(diff), "media_diferenca": round(sum(diff.values()) / len(diff), 3) if diff else None,
            "repete": None if r is None else round(r, 3), "repete_pares": len(pairs), "previsao_pares": len(data[1.0]),
            "ganho_pct": {str(w): round(100 * (tot - sum(e.values())) / tot, 3) for w, e in err.items()} if tot else {},
            "temporadas_melhores": {str(w): f"{sum(e[s] < err[1.0][s] for s in e)}/{len(e)}" for w, e in err.items() if w != 1}}
    log.info("jogos grandes: %s", res)
    return res

"""Distância entre as ligas para goleiros, em desvios-padrão do score dentro da liga (mart.gk_league_gap).

Gols sofridos e % de defesas de uma liga dependem tanto dos ataques quanto dos goleiros dela, então a média deles não
diz se os goleiros são melhores. O que diz é o mesmo goleiro em duas ligas. Com x = quantos desvios acima da média da
liga a ele ficou numa temporada e y = o mesmo na liga b, na temporada seguinte:

    g(a) − g(b) = y − β·x          g(liga principal do país) = 0

β é quanto dessa vantagem se repete de um ano para o outro em quem ficou na mesma liga: sem ele, quem sobe depois de um
ano ótimo pareceria piorar só por voltar ao normal. Poucos goleiros trocam de liga, então a distância é puxada para a
dos jogadores de linha, medida com a mesma conta, com o peso de gk_gap_prior trocas:

    menor soma de  peso × (g(a) − g(b) − d)²  +  n0 × (g(liga) − g_linha(liga))²

Só entre ligas do mesmo país (hoje, Séries A e B do Brasil). Entre países, as ligas principais contam como iguais para
goleiros: em 28/12/2026 só um goleiro com minutos nas duas pontas trocou o Brasil pela Europa, e entre as europeias a
distância dos jogadores de linha não melhorou a previsão de quem trocou (22 trocas; erro 0,74 sem ela, 0,88 com ela).

Liga sem nenhuma troca de jogador de linha usa a distância do nível: γ·ln(força Opta) (level.py).

Limitação: quem troca de liga também troca de time, e no goleiro o time pesa muito nos gols sofridos. O promovido vira
azarão, o que aumenta a distância medida; a puxada para os jogadores de linha segura parte disso.
"""
from __future__ import annotations

import logging
from collections import defaultdict

import psycopg

from .calibrate import REFERENCE, solve
from .level import league_prior, league_shift, read_gamma

log = logging.getLogger(__name__)
MIN_MINUTES = 900
CHANGE = 0.02          # mudança que justifica recalcular o mart


def pairs(rows: list[tuple]) -> tuple[list, list]:
    """rows: (jogador, liga, temporada, função, minutos, σ na liga) -> (quem ficou, quem trocou), em temporadas
    vizinhas e na mesma função: [(jogador, liga a, liga b, x, y, peso)]."""
    by = defaultdict(dict)
    for pid, lg, season, role, mins, sig in rows:
        by[(pid, role)].setdefault(season, []).append((lg, mins, sig))
    stay, move = [], []
    for (pid, _), seasons in by.items():
        for s, now in seasons.items():
            for la, ma, x in now:
                for lb, mb, y in seasons.get(s + 1, ()):
                    (stay if la == lb else move).append((pid, la, lb, x, y, 1 / (1 / ma + 1 / mb) / 900))
    return stay, move


def persistence(stay: list) -> float:
    """β: inclinação de y contra x em quem ficou na liga."""
    sw = sum(p[5] for p in stay)
    if len(stay) < 30:
        return 0.0
    mx, my = sum(p[3] * p[5] for p in stay) / sw, sum(p[4] * p[5] for p in stay) / sw
    sxx = sum(p[5] * (p[3] - mx) ** 2 for p in stay)
    return max(0.0, sum(p[5] * (p[3] - mx) * (p[4] - my) for p in stay) / sxx) if sxx else 0.0


def gaps(move: list, beta: float, leagues: list[str], prior: dict | None = None, n0: float = 0.0,
         ref: str = REFERENCE) -> dict[str, float]:
    """{liga: g}, com ref em 0. Liga sem troca nenhuma fica na prior (ou em 0)."""
    leagues = [lg for lg in leagues if lg != ref]
    idx = {lg: i for i, lg in enumerate(leagues)}
    idx[ref] = -1
    eqs = [(idx[a], idx[b], y - beta * x, w) for _, a, b, x, y, w in move if a in idx and b in idx]
    if prior and n0:
        eqs += [(i, -1, prior.get(lg, 0.0) - prior.get(ref, 0.0), n0) for lg, i in idx.items() if i >= 0]
    return {ref: 0.0, **dict(zip(leagues, solve(len(leagues), eqs)))}


def by_country(move: list, beta: float, field: dict, country: dict, n0: float) -> dict[str, float]:
    """A distância de cada liga até a principal do país (a mais forte nos jogadores de linha), só com trocas dentro dele."""
    out = {}
    for c in set(country.values()):
        lgs = sorted(lg for lg in field if country.get(lg) == c)
        if lgs:
            out.update(gaps(move, beta, lgs, field, n0, max(lgs, key=field.get)))
    return out


def error(move: list, beta: float, gap_for) -> float | None:
    """Erro quadrático médio ao prever o goleiro que trocou de liga: y ≈ β·x + g(a) − g(b). gap_for(jogador) devolve
    as distâncias medidas sem ele."""
    sw = sum(p[5] for p in move)
    if not sw:
        return None
    tot, cache = 0.0, {}
    for pid, a, b, x, y, w in move:
        if pid not in cache:
            cache[pid] = gap_for(pid)
        g = cache[pid]
        tot += w * (y - beta * x - g.get(a, 0.0) + g.get(b, 0.0)) ** 2
    return tot / sw


def fit(conn: psycopg.Connection) -> dict:
    rows = conn.execute(
        """SELECT s.player_id, x.external_id, s.season, s.position_group, ps.minutes,
                  least(3, greatest(-3, (s.raw - s.raw_mu) / nullif(s.raw_sd, 0)))::float
           FROM mart.player_score s
           JOIN mart.player_season ps USING (player_id, competition_id, season)
           JOIN core.external_id x ON x.source = 'api_football' AND x.entity = 'competition' AND x.internal_id = s.competition_id
           WHERE ps.minutes >= %s AND s.raw IS NOT NULL AND s.raw_sd > 0""", (MIN_MINUTES,)).fetchall()
    n0 = float((conn.execute("SELECT value FROM etl.setting WHERE key = 'gk_gap_prior'").fetchone() or ["40"])[0])
    is_gk = lambda r: r[3] in ("gk", "GK")
    leagues = sorted({r[1] for r in rows} - {REFERENCE})
    country = dict(conn.execute(
        """SELECT x.external_id, coalesce(c.country, x.external_id) FROM core.competition c
           JOIN core.external_id x ON x.source = 'api_football' AND x.entity = 'competition' AND x.internal_id = c.competition_id"""))
    f_stay, f_move = pairs([r for r in rows if not is_gk(r)])
    g_stay, g_move = pairs([r for r in rows if is_gk(r)])
    f_beta, g_beta = persistence(f_stay), persistence(g_stay)
    field = gaps(f_move, f_beta, leagues)
    gamma, opta, seen = read_gamma(conn), league_prior(conn), {lg for p in f_move for lg in p[1:3]}
    for lg, cid in conn.execute("""SELECT external_id, internal_id FROM core.external_id
                                   WHERE source = 'api_football' AND entity = 'competition'"""):
        if lg in field and lg not in seen and lg != REFERENCE:
            field[lg] = league_shift(gamma, opta.get(cid, 1.0))
    home = [p for p in g_move if country.get(p[1]) == country.get(p[2])]
    used = by_country(home, g_beta, field, country, n0)
    only = by_country(home, g_beta, field, country, 0.0)
    top = {country[lg]: lg for lg, g in used.items() if g == 0.0}
    movers = defaultdict(set)
    for pid, a, b, *_ in home:
        movers[a].add(pid)
        movers[b].add(pid)
    # erro em goleiro que trocou de liga, medido sem ele: sem distância, e com a usada
    loo = lambda pid: by_country([p for p in home if p[0] != pid], g_beta, field, country, n0)
    err = {name: {"n": len(sub), "sem_distancia": error(sub, g_beta, lambda pid: {}), "usado": error(sub, g_beta, loo)}
           for name, sub in (("mesmo_pais", home), ("todas", g_move))}
    old = dict(conn.execute("""SELECT x.external_id, g.gap::float FROM mart.gk_league_gap g
                               JOIN core.external_id x ON x.source = 'api_football' AND x.entity = 'competition'
                                                      AND x.internal_id = g.competition_id"""))
    changed = any(abs(used[lg] - old.get(lg, 0.0)) > CHANGE for lg in used) or any(lg not in used and g for lg, g in old.items())
    if changed or not old:
        with conn.transaction():
            conn.execute("DELETE FROM mart.gk_league_gap")
            for lg, g in used.items():
                conn.execute(
                    """INSERT INTO mart.gk_league_gap (competition_id, gap, gap_gk, gap_field, movers)
                       SELECT internal_id, %s, %s, %s, %s FROM core.external_id
                       WHERE source = 'api_football' AND entity = 'competition' AND external_id = %s""",
                    (g, only[lg] if movers.get(lg) else None, field[lg] - field[top[country[lg]]], len(movers.get(lg, ())), lg))
    info = {"beta": round(g_beta, 2), "beta_linha": round(f_beta, 2),
            "ligas": {lg: {"usado": round(g, 2), "goleiros": round(only[lg], 2), "linha": round(field[lg] - field[top[country[lg]]], 2),
                           "n": len(movers.get(lg, ()))} for lg, g in used.items() if g},
            "erro_quem_trocou": {k: {kk: round(v, 3) if isinstance(v, float) else v for kk, v in e.items()} for k, e in err.items()}}
    log.info("goleiros, distância das ligas: %s", info)
    return {"changed": changed, **info}

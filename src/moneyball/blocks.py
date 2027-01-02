"""Rendimento de um jogador num grupo de jogos (contra times fortes, jogos de copa...), na mesma régua do score mundo.

O score da temporada sai do valor tratado de cada métrica (mart.player_metric.value_model). Aqui o grupo de jogos passa
pelo mesmo tratamento (posse do time no jogo, minutos saindo do banco) e pela mesma régua (média e desvio de quem tem o
mínimo de minutos na função, com o nível da liga), sem mexer nela. O resultado fica em σ: desvios-padrão acima da média
da função no mundo, a escala de level.py.
"""
from __future__ import annotations

import math
from collections import defaultdict
from typing import Callable, Iterable

import psycopg

from .metrics import apply_strength, league_strength
from .shrink import GK_METRICS, MATCH_METRICS, PADJ

COLS = ("goals", "pen_scored", "assists", "shots", "shots_on", "key_passes", "passes", "tackles", "interceptions",
        "blocks", "duels", "duels_won", "dribbles", "dribbles_won", "fouls_drawn", "fouls_committed", "yellow", "red",
        "saves", "conceded")
METRICS = {**MATCH_METRICS, **GK_METRICS}


def empty() -> dict:
    """Soma de um grupo de jogos: x = {métrica: [soma, base]}, com base em minutos (por 90) ou tentativas (taxas)."""
    return {"min": 0, "n": 0, "z": 0.0, "x": defaultdict(lambda: [0.0, 0.0])}


class Scorer:
    """Peças do score mundo da temporada, para refazer a conta com jogos a mais, a menos ou com outro peso."""

    def __init__(self, conn: psycopg.Connection):
        self.weights: dict[str, dict[str, float]] = defaultdict(dict)
        for prof, metric, w in conn.execute("SELECT profile, metric, weight::float FROM mart.profile_weight WHERE weight > 0"):
            self.weights[prof][metric] = w
        self.kind = {m: (d, k) for m, d, k in conn.execute("SELECT metric, direction, kind FROM mart.metric_def")}
        self.bench = dict(conn.execute("SELECT metric, factor::float FROM mart.metric_bench_factor"))
        row = conn.execute("SELECT value FROM etl.setting WHERE key = 'league_scale_defensive'").fetchone()
        self.scale_defensive = bool(row and row[0] == "1")
        self.strength = {cid: (float(a), float(o)) for cid, a, o in conn.execute(
            """SELECT competition_id, coalesce(strength_attack, strength)::float,
                      coalesce(strength_other, strength)::float FROM mart.competition_level""")}
        self.curve = {(s, g): (mu, sd) for s, g, mu, sd in conn.execute(
            "SELECT DISTINCT season, position_group, raw_mu::float, raw_sd::float FROM mart.player_score_adj")}
        self.ref = {(s, g, m): (mu, sd) for s, g, m, mu, sd in conn.execute(
            """SELECT a.season, a.position_group, a.metric, avg(a.value_adj * d.direction)::float,
                      stddev_pop(a.value_adj * d.direction)::float
               FROM mart.player_metric_adj a JOIN mart.metric_def d USING (metric)
               JOIN mart.profile_weight w ON w.profile = a.position_group AND w.metric = a.metric AND w.weight > 0
               WHERE a.eligible GROUP BY 1, 2, 3""")}
        # goleiro (042_gk_level.sql): régua da própria liga, mais a distância da liga
        self.gk_gap = dict(conn.execute("SELECT competition_id, gap::float FROM mart.gk_league_gap"))
        self.gk_curve = {(c, s, g): (mu, sd) for c, s, g, mu, sd in conn.execute(
            """SELECT DISTINCT competition_id, season, position_group, raw_mu::float, raw_sd::float FROM mart.player_score
               WHERE position_group IN ('gk', 'GK')""")}
        self.gk_ref = {(c, s, g, m): (mu, sd) for c, s, g, m, mu, sd in conn.execute(
            """SELECT a.competition_id, a.season, a.position_group, a.metric, avg(a.value * d.direction)::float,
                      stddev_pop(a.value * d.direction)::float
               FROM mart.player_metric_adj a JOIN mart.metric_def d USING (metric)
               WHERE a.eligible AND a.position_group IN ('gk', 'GK') GROUP BY 1, 2, 3, 4""")}
        # (jogador, competição, temporada) -> [função, minutos, {métrica: (valor tratado, base, K)}]
        self.base: dict[tuple, list] = {}
        for pid, comp, season, role, mins, metric, vm, att, k in conn.execute(
                """SELECT pm.player_id, pm.competition_id, pm.season, pm.position_group, pm.minutes, pm.metric,
                          pm.value_model, pm.att::float, pm.k::float
                   FROM mart.player_metric pm
                   JOIN mart.profile_weight w ON w.profile = pm.position_group AND w.metric = pm.metric AND w.weight > 0
                   WHERE pm.scored AND pm.value_model IS NOT NULL"""):
            b = self.base.setdefault((pid, comp, season), [role, mins, {}])
            b[2][metric] = (vm, float(mins) if att is None else att, k)

    def add(self, acc: dict, role: str, r: dict, z: float = 0.0) -> None:
        """Soma um jogo (linha de rows) ao grupo."""
        mins = r["minutes"]
        acc["min"] += mins
        acc["n"] += 1
        acc["z"] += z * mins
        poss = r.get("possession")
        padj = 1.0 if poss is None else 2 / (1 + math.exp(-0.1 * (float(poss) - 50)))
        for m in self.weights.get(role, ()):
            fn = METRICS.get(m)
            if fn is None:
                continue            # métrica da PitchAPI ou sem jogo a jogo: fica o valor da temporada
            num, den = fn(r)
            x = acc["x"][m]
            if den is None:
                x[0] += 90 * num * (padj if m in PADJ else 1) / (self.bench.get(m, 1.0) if r["substitute"] else 1)
                x[1] += mins
            elif num <= den:        # mais acertos que tentativas: erro de dado
                x[0] += num
                x[1] += den

    def sigma(self, key: tuple, values: dict[str, float] | None = None) -> float | None:
        """σ no mundo da temporada (values troca o valor tratado de algumas métricas)."""
        role, _, ms = self.base[key]
        comp, season = key[1], key[2]
        gk = role in ("gk", "GK")
        s_att, s_oth = (1.0, 1.0) if gk else self.strength.get(comp, (1.0, 1.0))
        num = den = 0.0
        for m, (vm, _, _) in ms.items():
            ref = self.gk_ref.get((comp, season, role, m)) if gk else self.ref.get((season, role, m))
            if ref is None or ref[0] is None:
                continue
            v = (values or {}).get(m, vm)
            d, kind = self.kind[m]
            v = apply_strength(v, kind, d, league_strength(m, s_att, s_oth, self.scale_defensive))
            mu, sd = ref
            z = (v * d - mu) / sd if sd > 1e-9 * (abs(mu) + 1) else 0.0
            w = self.weights[role][m]
            num += w * (50 + 50 / 3 * max(-3.0, min(3.0, z)))
            den += w
        mu, sd = self.curve.get((season, role), (None, None))
        if not sd or den < 0.5 * sum(self.weights[role].values()):
            return None
        pts = num / den
        if gk:
            lmu, lsd = self.gk_curve.get((comp, season, role), (None, None))
            pts = 50 + 50 / 3 * ((pts - lmu) / lsd + self.gk_gap.get(comp, 0.0)) if lsd else 50 + 50 / 3 * self.gk_gap.get(comp, 0.0)
        return (pts - mu) / sd

    def pooled(self, key: tuple, acc: dict, w: float) -> float | None:
        """σ da temporada com os jogos do grupo somados com peso w, antes da puxada para a média."""
        vals = {}
        for m, (vm, n, k) in self.base[key][2].items():
            if m in acc["x"]:
                x, nx = acc["x"][m]
                vals[m] = (vm * (n + k) + w * x) / (n + k + w * nx)
        return self.sigma(key, vals)

    def share(self, key: tuple, acc: dict, w: float) -> float:
        """Quanto do rendimento do grupo chega ao σ de pooled, já com a puxada para a média: é nessa proporção que o
        efeito da força do adversário (medido sem puxada, em raw) tem que ser descontado."""
        role, _, ms = self.base[key]
        num = den = 0.0
        for m, (_, n, k) in ms.items():
            if m in acc["x"]:
                wm, nx = self.weights[role][m], acc["x"][m][1]
                num += wm * w * nx / (n + k + w * nx)
                den += wm
        return num / den if den else 0.0

    def raw(self, key: tuple, acc: dict, other: dict | None = None) -> float | None:
        """σ só com os jogos do grupo, sem puxada (para comparar dois grupos do mesmo jogador). Métrica sem base num
        dos dois grupos fica com o valor da temporada nos dois."""
        vals = {m: x / n for m, (x, n) in acc["x"].items()
                if n and m in self.base[key][2] and (other is None or other["x"][m][1])}
        return self.sigma(key, vals)


def rows(conn: psycopg.Connection, cup: bool) -> Iterable[dict]:
    """Jogo a jogo das ligas (cup=False) ou das copas, com o adversário e a posse do time. Fora os jogos sem
    estatística (a API só traz os minutos): somariam minutos sem nenhuma ação."""
    names = ("player_id", "team_id", "opp", "fixture_id", "competition_id", "season", "minutes", "substitute",
             "possession", *COLS)
    cur = conn.execute(
        f"""WITH ok AS (SELECT fixture_id FROM core.player_match_stats GROUP BY 1 HAVING count(passes) >= 11)
            SELECT ms.player_id, ms.team_id, CASE WHEN ms.team_id = f.home_team_id THEN f.away_team_id ELSE f.home_team_id END,
                   f.fixture_id, f.competition_id, f.season, ms.minutes, coalesce(ms.substitute, false), ts.possession::float,
                   {", ".join(f"coalesce(ms.{c}, 0)" for c in COLS)}
            FROM core.player_match_stats ms
            JOIN ok USING (fixture_id)
            JOIN core.fixture f USING (fixture_id)
            JOIN core.competition c USING (competition_id)
            LEFT JOIN core.fixture_team_stats ts ON ts.fixture_id = f.fixture_id AND ts.team_id = ms.team_id
            WHERE ms.minutes > 0 AND (c.kind IS NOT DISTINCT FROM 'Cup') = %s""", (cup,))
    for r in cur:
        yield dict(zip(names, r))


def group(sc: Scorer, matches: Iterable[dict], labels: Callable[[dict], Iterable[tuple[str, float]]]) -> dict:
    """{(jogador, competição, temporada): {grupo: soma}}. labels(jogo) diz em que grupos o jogo entra, com a força do
    adversário em cada um."""
    out: dict = defaultdict(dict)
    for r in matches:
        key = (r["player_id"], r["competition_id"], r["season"])
        b = sc.base.get(key)
        if b is None:
            continue
        for lab, z in labels(r):
            g = out[key]
            if lab not in g:
                g[lab] = empty()
            sc.add(g[lab], b[0], r, z)
    return out

"""Pesos do score ajustados contra resultado, com validação fora da amostra.

Pergunta: o score médio do elenco acompanha o saldo de gols por jogo do time? Para cada função (zagueiro,
volante...), cada time-temporada vira uma linha: o percentil médio (ponderado por minutos) dos jogadores
daquela função em cada métrica do perfil → saldo de gols por jogo do time, padronizado dentro da liga e
temporada (o 1º do Brasileirão e o 1º da Premier valem o mesmo +z). Uma regressão com pesos ≥ 0 (ridge,
gradiente projetado; poucas variáveis, sem numpy) diz quanto cada métrica ajuda. O peso final mistura o
manual com o ajustado (etl.setting weights_prior_share) e entra em mart.profile_weight.

Validação: ajusta com as temporadas completas mais antigas e mede na mais recente (que não entrou no
ajuste) a correlação entre o score médio do time e o saldo de gols, para quatro versões: pesos manuais com a
nota da API (como era), manuais sem a nota, ajustados e a nota da API sozinha. Fica em mart.score_validation.

Limitação: time bom infla números individuais (atacante de time que ataca muito finaliza mais), então
"acompanha o resultado" não prova que a métrica causa vitória; prova que o score separa elencos fortes de
fracos, que é o mínimo que se espera dele.
"""
from __future__ import annotations

import logging
import math
from collections import defaultdict

import psycopg

log = logging.getLogger(__name__)

ROLES = ("gk", "cb", "fb", "dm", "b2b", "am", "w", "st")


def _setting(conn: psycopg.Connection, key: str, default: float) -> float:
    row = conn.execute("SELECT value FROM etl.setting WHERE key = %s", (key,)).fetchone()
    return float(row[0]) if row else default


def nnls_ridge(X: list[list[float]], y: list[float], lam: float = 0.1, iters: int = 4000) -> list[float]:
    """min ‖y − Xb‖²/n + λ‖b‖² com b ≥ 0 (gradiente projetado; X padronizado)."""
    n, k = len(X), len(X[0])
    xtx = [[sum(X[r][i] * X[r][j] for r in range(n)) / n for j in range(k)] for i in range(k)]
    xty = [sum(X[r][i] * y[r] for r in range(n)) / n for i in range(k)]
    lip = max(sum(abs(v) for v in row) for row in xtx) + lam
    b = [0.0] * k
    for _ in range(iters):
        g = [sum(xtx[i][j] * b[j] for j in range(k)) - xty[i] + lam * b[i] for i in range(k)]
        b = [max(0.0, b[i] - g[i] / lip) for i in range(k)]
    return b


def pearson(x: list[float], y: list[float]) -> float | None:
    n = len(x)
    if n < 3:
        return None
    mx, my = sum(x) / n, sum(y) / n
    sxy = sum((a - mx) * (b - my) for a, b in zip(x, y))
    sxx = sum((a - mx) ** 2 for a in x)
    syy = sum((b - my) ** 2 for b in y)
    return sxy / math.sqrt(sxx * syy) if sxx and syy else None


def _normalize(w: dict[str, float]) -> dict[str, float]:
    s = sum(w.values())
    return {k: v / s for k, v in w.items()} if s else {}


class Data:
    def __init__(self, conn: psycopg.Connection):
        # resultado: saldo de gols por jogo, padronizado dentro de cada competição e temporada
        res = defaultdict(dict)
        rows = conn.execute(
            "SELECT team_id, competition_id, season, gd_per_game::float, games FROM mart.team_season_result").fetchall()
        most = defaultdict(int)
        for _, comp, season, _, games in rows:
            most[(comp, season)] = max(most[(comp, season)], games)
        for team, comp, season, gd, games in rows:
            if games >= 0.5 * most[(comp, season)]:  # time que jogou pouco (dado faltando) fica de fora
                res[(comp, season)][team] = gd
        self.y = {}
        for (comp, season), teams in res.items():
            vals = list(teams.values())
            mu = sum(vals) / len(vals)
            sd = math.sqrt(sum((v - mu) ** 2 for v in vals) / len(vals)) or 1.0
            for team, v in teams.items():
                self.y[(team, comp, season)] = (v - mu) / sd
        # competição-temporada completa: 95%+ das partidas encerradas
        self.complete = {(c, s) for c, s, share in conn.execute(
            """SELECT competition_id, season, avg((status IN ('FT', 'AET', 'PEN'))::int)
               FROM core.fixture GROUP BY 1, 2""") if share >= 0.95}
        # percentis na própria liga (o resultado também está padronizado dentro da liga)
        self.pct: dict[tuple, dict] = {}
        for pid, comp, season, role, metric, pct in conn.execute(
                """SELECT player_id, competition_id, season, position_group, metric, percentile::float
                   FROM mart.player_percentile WHERE eligible AND percentile IS NOT NULL AND position_group = ANY(%s)""",
                (list(ROLES),)):
            self.pct.setdefault((pid, comp, season), {"role": role, "m": {}})["m"][metric] = pct
        # minutos de cada jogador em cada time
        self.roster = defaultdict(list)  # (team, comp, season) -> [(player_key, minutes)]
        for pid, comp, season, team, mins in conn.execute(
                """SELECT player_id, competition_id, season, team_id, minutes FROM core.player_season_stats
                   WHERE source = 'api_football' AND minutes > 0"""):
            if (pid, comp, season) in self.pct:
                self.roster[(team, comp, season)].append(((pid, comp, season), mins))
        self.prior = defaultdict(dict)
        for role, metric, w in conn.execute(
                "SELECT profile, metric, coalesce(weight_prior, weight)::float FROM mart.profile_weight WHERE profile = ANY(%s)",
                (list(ROLES),)):
            self.prior[role][metric] = w

    def teams(self, comp_seasons: set) -> list[tuple]:
        return [k for k in self.y if (k[1], k[2]) in comp_seasons and self.roster.get(k)]

    def role_features(self, role: str, metrics: list[str], keys: list[tuple]):
        X, y = [], []
        for key in keys:
            acc = [0.0] * len(metrics)
            tot = [0.0] * len(metrics)
            for pk, mins in self.roster[key]:
                p = self.pct[pk]
                if p["role"] != role:
                    continue
                for i, m in enumerate(metrics):
                    if m in p["m"]:
                        acc[i] += p["m"][m] * mins
                        tot[i] += mins
            if not any(tot):
                continue
            X.append([acc[i] / tot[i] if tot[i] else 50.0 for i in range(len(metrics))])
            y.append(self.y[key])
        return X, y

    def team_score(self, weights: dict, keys: list[tuple]) -> tuple[list[float], list[float]]:
        xs, ys = [], []
        for key in keys:
            s = t = 0.0
            for pk, mins in self.roster[key]:
                p = self.pct[pk]
                w = weights.get(p["role"]) or {}
                num = sum(wm * p["m"][m] for m, wm in w.items() if m in p["m"])
                den = sum(wm for m, wm in w.items() if m in p["m"])
                if den:
                    s += mins * num / den
                    t += mins
            if t:
                xs.append(s / t)
                ys.append(self.y[key])
        return xs, ys


def fit(data: Data, comp_seasons: set, share: float) -> dict[str, dict[str, float]]:
    keys = data.teams(comp_seasons)
    out = {}
    for role in ROLES:
        prior = data.prior.get(role) or {}
        metrics = sorted(prior)
        if not metrics:
            continue
        X, y = data.role_features(role, metrics, keys)
        fitted = {}
        if len(X) >= 30:
            means = [sum(c) / len(X) for c in zip(*X)]
            sds = [math.sqrt(sum((v - mu) ** 2 for v in c) / len(X)) or 1.0 for c, mu in zip(zip(*X), means)]
            Z = [[(v - mu) / sd for v, mu, sd in zip(row, means, sds)] for row in X]
            b = nnls_ridge(Z, y)
            fitted = _normalize({m: b[i] / sds[i] for i, m in enumerate(metrics)})
        pn = _normalize(prior)
        final = {m: share * pn[m] + (1 - share) * fitted.get(m, pn[m]) for m in metrics} if fitted else dict(pn)
        scale = sum(prior.values())
        out[role] = {"final": {m: round(v * scale, 3) for m, v in final.items()},
                     "fit": {m: round(fitted[m] * scale, 3) for m in metrics} if fitted else {}}
    return out


def fit_weights(conn: psycopg.Connection) -> dict:
    data = Data(conn)
    share = _setting(conn, "weights_prior_share", 0.5)
    min_teams = _setting(conn, "weights_min_teams", 200)
    complete = {cs for cs in data.complete if any(k[1:] == cs for k in data.y)}
    seasons = sorted({s for _, s in complete})
    # temporada de teste: a mais recente em que todas as competições carregadas estão completas
    loaded = defaultdict(set)
    for c, s in {(k[1], k[2]) for k in data.y}:
        loaded[s].add(c)
    full = [s for s in seasons if all((c, s) in complete for c in loaded[s])]
    if len(data.teams(complete)) < min_teams or len(full) < 2:
        log.info("pesos: dados insuficientes para ajustar (%s times)", len(data.teams(complete)))
        return {"changed": False, "skipped": True}

    test = max(full)
    train = {cs for cs in complete if cs[1] < test}
    test_keys = data.teams({cs for cs in complete if cs[1] == test})
    manual = {r: dict(w) for r, w in data.prior.items()}
    with_rating = {r: {**w, "rating": 1.5 if r == "gk" else 1.0} for r, w in manual.items()}
    variants = {
        "manual_com_nota": ("Pesos manuais com a nota da API (como era)", with_rating),
        "manual": ("Pesos manuais, sem a nota", manual),
        "ajustado": ("Pesos ajustados contra resultado", {r: v["final"] for r, v in fit(data, train, share).items()}),
        "nota_api": ("Só a nota da API", {r: {"rating": 1.0} for r in ROLES}),
    }
    train_txt = ", ".join(str(s) for s in sorted({s for _, s in train}))
    validation = {}
    with conn.transaction():
        for key, (label, w) in variants.items():
            xs, ys = data.team_score(w, test_keys)
            r = pearson(xs, ys)
            validation[key] = None if r is None else round(r, 3)
            conn.execute("""INSERT INTO mart.score_validation (variant, label, train_seasons, test_season, teams, corr, computed_at)
                            VALUES (%s, %s, %s, %s, %s, %s, now())
                            ON CONFLICT (variant) DO UPDATE SET label = EXCLUDED.label, train_seasons = EXCLUDED.train_seasons,
                              test_season = EXCLUDED.test_season, teams = EXCLUDED.teams, corr = EXCLUDED.corr,
                              computed_at = EXCLUDED.computed_at""",
                         (key, label, train_txt, test, len(xs), validation[key]))

        # pesos de produção: ajustados com todas as competições-temporada completas
        prod = fit(data, complete, share)
        current = {(r, m): float(w) for r, m, w in conn.execute(
            "SELECT profile, metric, weight FROM mart.profile_weight WHERE profile = ANY(%s)", (list(ROLES),))}
        changed = False
        for role, v in prod.items():
            for m, w in v["final"].items():
                if abs(current.get((role, m), 0) - w) > 0.01:
                    changed = True
                conn.execute("UPDATE mart.profile_weight SET weight = %s, weight_fit = %s WHERE profile = %s AND metric = %s",
                             (w, v["fit"].get(m), role, m))
    log.info("pesos: validação em %s (%s times) %s; mudou=%s", test, len(test_keys), validation, changed)
    return {"changed": changed, "validation": validation, "test_season": test, "teams": len(test_keys)}

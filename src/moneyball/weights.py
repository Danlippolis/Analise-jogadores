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

import json
import logging
import math
from collections import defaultdict

import psycopg

log = logging.getLogger(__name__)

ROLES = ("gk", "cb", "fb", "dm", "b2b", "am", "w", "st")
# métricas da PitchAPI (029_pitchapi.sql): não entram no ajuste comum (as temporadas antigas não têm); cada uma só
# ganha peso numa função se passar em adv_test
ADV_METRICS = ("prog_passes90", "passes_box90", "prog_carries90", "carries_final3_90", "sca90", "xag90",
               "xg_buildup90", "xt90", "clearances90", "aerials_won90", "aerial_pct",
               "sca_open90", "losses90", "vaep_off90", "vaep_def90", "npxg90", "npxg_shot", "goals_xg90",
               "gk_prevented90", "gk_sweeper90", "gk_claim_pct", "dribbled_past90")
ADV_GK = ("gk_prevented90", "gk_sweeper90", "gk_claim_pct")   # só concorrem no goleiro (e o goleiro só a elas)
ADV_GAIN = 0.01      # ganho mínimo na correlação com o saldo do time na temporada de teste
ADV_CONFIRM = 0.005  # ganho mínimo na temporada seguinte (confirmação)
ADV_MOVED_MIN = 20   # pares de quem trocou de time para usar o critério de estabilidade fora do time
ADV_MOVED_TOL = 0.01
# xG na construção soma o xG das jogadas do time em que o jogador tocou: mede o ataque do time tanto quanto o
# jogador, então acompanharia o saldo de gols por construção. Fica visível, mas não concorre a peso
ADV_TEAM_DRIVEN = ("xg_buildup90",)
ADV_REDUNDANT = 0.85   # candidata quase igual (correlação) a uma métrica que já pesa na função: fica fora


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


def score_method(conn: psycopg.Connection) -> str:
    row = conn.execute("SELECT value FROM etl.setting WHERE key = 'score_method'").fetchone()
    return "pct" if row and row[0] == "pct" else "z"


def _standardize(res: dict) -> dict:
    """{(comp, season): {team: valor}} -> {(team, comp, season): valor padronizado dentro da liga e temporada}."""
    out = {}
    for (comp, season), teams in res.items():
        vals = list(teams.values())
        mu = sum(vals) / len(vals)
        sd = math.sqrt(sum((v - mu) ** 2 for v in vals) / len(vals)) or 1.0
        for team, v in teams.items():
            out[(team, comp, season)] = (v - mu) / sd
    return out


class Data:
    def __init__(self, conn: psycopg.Connection):
        # resultado: saldo de gols por jogo, padronizado dentro de cada competição e temporada
        res = defaultdict(dict)
        rows = conn.execute(
            """SELECT team_id, competition_id, season, gd_per_game::float, games FROM mart.team_season_result
               JOIN core.competition c USING (competition_id) WHERE c.kind IS DISTINCT FROM 'Cup'""").fetchall()
        most = defaultdict(int)
        for _, comp, season, _, games in rows:
            most[(comp, season)] = max(most[(comp, season)], games)
        for team, comp, season, gd, games in rows:
            if games >= 0.5 * most[(comp, season)]:  # time que jogou pouco (dado faltando) fica de fora
                res[(comp, season)][team] = gd
        self.y = _standardize(res)
        # saldo de xG por jogo (API-Football), com menos sorte que o de gols; só time com xG em 80%+ dos jogos
        xg = defaultdict(lambda: [0, 0.0])
        for team, comp, season, d in conn.execute(
                """SELECT a.team_id, f.competition_id, f.season, (a.xg - b.xg)::float
                   FROM core.fixture_team_stats a
                   JOIN core.fixture_team_stats b ON b.fixture_id = a.fixture_id AND b.team_id <> a.team_id
                   JOIN core.fixture f ON f.fixture_id = a.fixture_id
                   WHERE a.xg IS NOT NULL AND b.xg IS NOT NULL AND f.status IN ('FT', 'AET', 'PEN')"""):
            x = xg[(comp, season, team)]
            x[0] += 1
            x[1] += d
        most_xg = defaultdict(int)
        for (comp, season, _), (n, _) in xg.items():
            most_xg[(comp, season)] = max(most_xg[(comp, season)], n)
        res_xg = defaultdict(dict)
        for (comp, season, team), (n, tot) in xg.items():   # time com xG em 80%+ dos jogos de quem mais tem
            if (team, comp, season) in self.y and n >= max(5, 0.8 * most_xg[(comp, season)]):
                res_xg[(comp, season)][team] = tot / n
        self.y_xg = _standardize({cs: t for cs, t in res_xg.items() if len(t) >= 4})
        # competição-temporada completa: 95%+ das partidas encerradas
        self.complete = {(c, s) for c, s, share in conn.execute(
            """SELECT competition_id, season, avg((status IN ('FT', 'AET', 'PEN'))::int)
               FROM core.fixture JOIN core.competition c USING (competition_id)
               WHERE c.kind IS DISTINCT FROM 'Cup' GROUP BY 1, 2""") if share >= 0.95}
        # percentis na própria liga (o resultado também está padronizado dentro da liga)
        # o que o score usa por métrica: pontos por desvio-padrão (score_method 'z') ou percentil ('pct')
        self.pct: dict[tuple, dict] = {}
        col = "zp" if score_method(conn) == "z" else "percentile"
        for pid, comp, season, role, metric, pct in conn.execute(
                f"""SELECT player_id, competition_id, season, position_group, metric, {col}::float
                   FROM mart.player_percentile WHERE eligible AND {col} IS NOT NULL AND position_group = ANY(%s)""",
                (list(ROLES),)):
            self.pct.setdefault((pid, comp, season), {"role": role, "m": {}})["m"][metric] = pct
        # minutos de cada jogador em cada time
        self.roster = defaultdict(list)  # (team, comp, season) -> [(player_key, minutes)]
        main: dict[tuple, tuple] = {}
        for pid, comp, season, team, mins in conn.execute(
                """SELECT player_id, competition_id, season, team_id, minutes FROM core.player_season_stats
                   WHERE source = 'api_football' AND minutes > 0"""):
            if (pid, comp, season) in self.pct:
                self.roster[(team, comp, season)].append(((pid, comp, season), mins))
                if mins > main.get((pid, season), (0, None))[0]:
                    main[(pid, season)] = (mins, team)
        self.team_of = {k: v[1] for k, v in main.items()}   # (jogador, temporada) -> time em que mais jogou
        self.prior = defaultdict(dict)
        for role, metric, w in conn.execute(
                "SELECT profile, metric, coalesce(weight_prior, weight)::float FROM mart.profile_weight WHERE profile = ANY(%s)",
                (list(ROLES),)):
            if metric not in ADV_METRICS:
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


# Métricas que podem medir estilo, não rendimento: quem organiza e solta a bola rápido quase não entra em duelo,
# não dribla e não sofre falta. Para volante e meia central, o teste abaixo decide se elas ficam no score.
STYLE_CANDIDATES = {
    "dm": ("duel_pct", "duels_won90", "dribbles90", "fouls_drawn90"),
    "b2b": ("duel_pct", "duels_won90", "dribbles90", "fouls_drawn90"),
}
STYLE_TOL = 0.005
STYLE_MIN = 30


def _player_score(p: dict, w: dict) -> float | None:
    den = sum(wm for m, wm in w.items() if m in p["m"])
    return sum(wm * p["m"][m] for m, wm in w.items() if m in p["m"]) / den if den else None


def role_team_corr(data: Data, role: str, w: dict, keys: list[tuple],
                   y: dict | None = None) -> tuple[float | None, int]:
    """Score médio (por minutos) só dos jogadores da função no time × saldo de gols do time (padronizado na liga);
    y: outro alvo (ex.: saldo de xG), só os times que ele tem."""
    y = data.y if y is None else y
    xs, ys = [], []
    for key in keys:
        if key not in y:
            continue
        s = t = 0.0
        for pk, mins in data.roster[key]:
            p = data.pct[pk]
            if p["role"] != role:
                continue
            v = _player_score(p, w)
            if v is not None:
                s += mins * v
                t += mins
        if t:
            xs.append(s / t)
            ys.append(y[key])
    return pearson(xs, ys), len(xs)


def role_stability(data: Data, role: str, w: dict, need: str | None = None,
                   moved: bool = False) -> tuple[float | None, int]:
    """Score em t × score em t+1, mesmo jogador na mesma função (percentis na própria liga). need: só temporadas
    em que o jogador tem essa métrica (para comparar com e sem ela nos mesmos pares). moved: só quem trocou de
    time entre os dois anos (o que se repete aí é do jogador, não do time)."""
    team_of = getattr(data, "team_of", {})
    by = {}
    for (pid, comp, season), p in data.pct.items():
        if p["role"] == role and (need is None or need in p["m"]):
            v = _player_score(p, w)
            if v is not None:
                by[(pid, season)] = v
    xs, ys = [], []
    for (pid, season), v in by.items():
        if (pid, season + 1) in by:
            if moved:
                a, b = team_of.get((pid, season)), team_of.get((pid, season + 1))
                if a is None or b is None or a == b:
                    continue
            xs.append(v)
            ys.append(by[(pid, season + 1)])
    return pearson(xs, ys), len(xs)


def style_test(data: Data, trained: dict, test_keys: list[tuple]) -> dict:
    """Para cada função de STYLE_CANDIDATES: tira as métricas candidatas uma a uma (começando pela que menos faz
    falta) e mantém fora as que não pioram, fora da amostra, nem a correlação do score da função com o saldo de
    gols do time (temporada de teste) nem a estabilidade de um ano para o outro, com folga de STYLE_TOL.
    Fica a métrica que ajuda a separar times bons de ruins ou que é estável: essa mede rendimento."""
    out = {}
    for role, cands in STYLE_CANDIDATES.items():
        w = dict(trained.get(role) or {})
        cands = [m for m in cands if w.get(m)]
        if not cands:
            continue
        base_c, n_teams = role_team_corr(data, role, w, test_keys)
        base_s, n_pairs = role_stability(data, role, w)
        if base_c is None or base_s is None or n_teams < STYLE_MIN or n_pairs < STYLE_MIN:
            continue   # pouco time ou pouco par: não dá para decidir, fica tudo como está

        def without(ms):
            ww = {m: v for m, v in w.items() if m not in ms}
            return role_team_corr(data, role, ww, test_keys)[0], role_stability(data, role, ww)[0]

        single = {m: without({m}) for m in cands}
        dropped: list[str] = []
        cur = (base_c, base_s)
        for m in sorted(cands, key=lambda m: -(single[m][0] or -9) - (single[m][1] or -9)):
            c, st = without(set(dropped) | {m})
            if c is not None and st is not None and c >= base_c - STYLE_TOL and st >= base_s - STYLE_TOL:
                dropped.append(m)
                cur = (c, st)
        out[role] = {"times": n_teams, "pares": n_pairs,
                     "com_todas": {"time": round(base_c, 3), "estabilidade": round(base_s, 3)},
                     "sem_cada": {m: {"time": None if v[0] is None else round(v[0], 3),
                                      "estabilidade": None if v[1] is None else round(v[1], 3)} for m, v in single.items()},
                     "fora": dropped,
                     "sem_as_que_sairam": {"time": round(cur[0], 3), "estabilidade": round(cur[1], 3)}}
    return out


def adv_test(data: Data, trained: dict, test_keys: list[tuple], next_keys: list[tuple]) -> dict:
    """Métricas da PitchAPI, uma função por vez (sem goleiro). Cada candidata entra com o peso médio das métricas da
    função (nada ajustado nos dados de teste) e fica se, com ela:
    - o score da função acompanha melhor o saldo de gols do time na temporada de teste (+ADV_GAIN);
    - acompanha melhor também na temporada seguinte, a confirmação (+ADV_CONFIRM, se tiver STYLE_MIN times);
    - não fica menos estável de um ano para o outro (folga STYLE_TOL, nos pares que têm a métrica);
    - não fica menos estável entre quem trocou de time (folga ADV_MOVED_TOL, se tiver ADV_MOVED_MIN pares): métrica
      que é do time some quando o jogador muda de time.
    Métricas de ADV_TEAM_DRIVEN não concorrem. Escolha gulosa: entra a de maior ganho, e as outras são testadas de
    novo em cima dela."""
    out = {}
    # alvo: saldo de xG por jogo se cobrir 90%+ dos times da temporada de teste; senão, o saldo de gols
    y_xg = getattr(data, "y_xg", {}) or {}
    use_xg = bool(test_keys) and sum(1 for k in test_keys if k in y_xg) >= 0.9 * len(test_keys)
    ty = y_xg if use_xg else data.y
    for role in ROLES:
        # goleiro: o saldo de xG não enxerga defesa (o xG é do chute, antes do goleiro), então fica o de gols
        ry = data.y if role == "gk" else ty
        corr = lambda ws, ks, role=role, ry=ry: role_team_corr(data, role, ws, ks, ry)
        w = {m: v for m, v in (trained.get(role) or {}).items() if v > 0}
        if not w:
            continue
        unit = sum(w.values()) / len(w)
        pool = ADV_GK if role == "gk" else [m for m in ADV_METRICS if m not in ADV_GK]
        cands = [m for m in pool if m not in ADV_TEAM_DRIVEN
                 and any(m in p["m"] for p in data.pct.values() if p["role"] == role)]
        base_c, n_teams = corr(w, test_keys)
        if not cands or base_c is None or n_teams < STYLE_MIN:
            continue
        base_n, n_next = corr(w, next_keys)
        use_next = base_n is not None and n_next >= STYLE_MIN

        def evaluate(ws: dict, m: str) -> dict:
            c = corr(ws, test_keys)[0]
            n = corr(ws, next_keys)[0] if use_next else None
            s_with, pairs = role_stability(data, role, ws, need=m)
            s_without = role_stability(data, role, {k: v for k, v in ws.items() if k != m}, need=m)[0]
            mv_with, mv_pairs = role_stability(data, role, ws, need=m, moved=True)
            mv_without = role_stability(data, role, {k: v for k, v in ws.items() if k != m}, need=m, moved=True)[0]
            return {"time": c, "seguinte": n, "estab": s_with, "estab_sem": s_without, "pares": pairs,
                    "estab_mudou": mv_with, "estab_mudou_sem": mv_without, "pares_mudou": mv_pairs}

        players = [p["m"] for p in data.pct.values() if p["role"] == role]

        def twin(m: str, ws: dict) -> str | None:
            """A métrica com peso de que m é quase uma cópia (correlação ≥ ADV_REDUNDANT entre os jogadores)."""
            for o in ws:
                pairs = [(p[m], p[o]) for p in players if m in p and o in p]
                if len(pairs) >= STYLE_MIN:
                    r = pearson([a for a, _ in pairs], [b for _, b in pairs])
                    if r is not None and abs(r) >= ADV_REDUNDANT:
                        return o
            return None

        cur, cur_c, cur_n = dict(w), base_c, base_n
        added, tried, twins = [], {}, {}
        while True:
            best = None
            for m in cands:
                if m in added:
                    continue
                t = twin(m, cur)
                if t:
                    twins[m] = t
                    continue
                r = evaluate({**cur, m: unit}, m)
                tried.setdefault(m, r)
                ok = (r["time"] is not None and r["time"] >= cur_c + ADV_GAIN
                      and (not use_next or (r["seguinte"] is not None and r["seguinte"] >= cur_n + ADV_CONFIRM))
                      and r["estab"] is not None and r["estab_sem"] is not None and r["pares"] >= STYLE_MIN
                      and r["estab"] >= r["estab_sem"] - STYLE_TOL
                      and (r["pares_mudou"] < ADV_MOVED_MIN or r["estab_mudou"] is None or r["estab_mudou_sem"] is None
                           or r["estab_mudou"] >= r["estab_mudou_sem"] - ADV_MOVED_TOL))
                if ok and (best is None or r["time"] > best[1]["time"]):
                    best = (m, r)
            if not best:
                break
            m, r = best
            added.append(m)
            cur[m] = unit
            cur_c, cur_n = r["time"], r["seguinte"] if use_next else cur_n
        rnd = lambda v: None if v is None else round(v, 3)
        out[role] = {"alvo": "saldo de xG" if ry is y_xg else "saldo de gols", "times": n_teams,
                     "times_seguinte": n_next if use_next else 0, "peso": round(unit, 3),
                     "sem": {"time": rnd(base_c), "seguinte": rnd(base_n) if use_next else None},
                     "com_cada": {m: {"time": rnd(r["time"]), "seguinte": rnd(r["seguinte"]), "estab": rnd(r["estab"]),
                                      "estab_sem": rnd(r["estab_sem"]), "pares": r["pares"],
                                      "estab_mudou": rnd(r["estab_mudou"]), "estab_mudou_sem": rnd(r["estab_mudou_sem"]),
                                      "pares_mudou": r["pares_mudou"]} for m, r in tried.items()},
                     "fora_do_teste": list(ADV_TEAM_DRIVEN), "quase_iguais": twins,
                     "entram": added,
                     "com_as_que_entraram": {"time": rnd(cur_c), "seguinte": rnd(cur_n) if use_next else None}}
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
        # métricas de estilo: decididas fora da amostra com os pesos do treino; as que saem ficam com peso 0
        trained = {r: v["final"] for r, v in fit(data, train, share).items()}
        style = style_test(data, trained, test_keys)
        for role, res in style.items():
            for m in res["fora"]:
                if m in prod.get(role, {}).get("final", {}):
                    prod[role]["final"][m] = 0.0
                if m in trained.get(role, {}):
                    trained[role][m] = 0.0
        # métricas da PitchAPI: as que passam entram com o peso médio da função; as outras ficam com peso 0
        next_keys = [k for k in data.y if k[2] > test and data.roster.get(k)]
        adv = adv_test(data, trained, test_keys, next_keys)
        for role, v in prod.items():
            fin = v["final"]
            unit = sum(x for x in fin.values() if x > 0) / max(1, sum(1 for x in fin.values() if x > 0))
            for m in ADV_METRICS:
                fin[m] = round(unit, 3) if m in (adv.get(role) or {}).get("entram", []) else 0.0
        conn.execute("""INSERT INTO etl.setting (key, value, note) VALUES ('adv_test', %s, 'teste das métricas da PitchAPI (weights.py)')
                        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value""",
                     (json.dumps({"test_season": test, "roles": adv}),))
        conn.execute("""INSERT INTO etl.setting (key, value, note) VALUES ('style_drop', %s, 'teste de estilo (weights.py)')
                        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value""",
                     (json.dumps({"test_season": test, "roles": style}),))
        current = {(r, m): float(w) for r, m, w in conn.execute(
            "SELECT profile, metric, weight FROM mart.profile_weight WHERE profile = ANY(%s)", (list(ROLES),))}
        changed = False
        for role, v in prod.items():
            for m, w in v["final"].items():
                if abs(current.get((role, m), 0) - w) > 0.01:
                    changed = True
                if m in ADV_METRICS:   # entrou: linha com o peso; não entrou: sem linha (fora do score)
                    if w > 0:
                        conn.execute("""INSERT INTO mart.profile_weight (profile, metric, weight) VALUES (%s, %s, %s)
                                        ON CONFLICT (profile, metric) DO UPDATE SET weight = EXCLUDED.weight""", (role, m, w))
                    else:
                        conn.execute("DELETE FROM mart.profile_weight WHERE profile = %s AND metric = %s", (role, m))
                    continue
                conn.execute("UPDATE mart.profile_weight SET weight = %s, weight_fit = %s WHERE profile = %s AND metric = %s",
                             (w, v["fit"].get(m), role, m))
    log.info("pesos: validação em %s (%s times) %s; estilo %s; avançadas %s; mudou=%s", test, len(test_keys), validation,
             json.dumps(style), json.dumps({r: v["entram"] for r, v in adv.items()}), changed)
    return {"changed": changed, "validation": validation, "test_season": test, "teams": len(test_keys), "style": style,
            "adv": adv}

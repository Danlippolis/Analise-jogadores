"""Características de jogo: o que o jogador faz muito mais que os outros da mesma função ("Passador", "Driblador"...).

Descreve o estilo, não a qualidade, e fica fora do score. Por temporada:

1. cada medida (por 90 ou %) é puxada para a média da função conforme os minutos e vira percentil entre os da
   mesma função em todas as ligas carregadas, sem ajuste de nível de liga (o ajuste é para qualidade);
2. cada característica é a média pesada dos percentis das medidas dela, e o resultado vira percentil de novo;
3. aparece quem fica entre os SHOW_PCT de cima. Medida sem dado sai da conta; com menos de MIN_COVER do peso, ou sem
   a medida obrigatória, a característica não é avaliada.

Teste (etl.setting 'trait_test'): característica de verdade se repete. Só é publicada a que tem correlação de um ano
para o outro de pelo menos MIN_STABLE, no mesmo jogador e função.

Fraquezas (WEAK): a mesma conta ao contrário, só com o que se espera da função e é defeito, não estilo (centroavante que
não desarma não aparece). O percentil é o da fraqueza: 90 = pior que 90% dos da função. Passe errado fica de fora: a
precisão de passe das fontes não é confiável.

Limite: nenhuma fonte dá a movimentação sem bola. "Ataca a profundidade" é um indício pelos impedimentos e pelas
finalizações em contra-ataque.
"""
from __future__ import annotations

import json
import logging
from collections import defaultdict

import psycopg
from psycopg.types.json import Jsonb

log = logging.getLogger(__name__)

SHOW_PCT = 80
MIN_COVER = 0.5
MIN_STABLE = 0.4
MIN_PAIRS = 60
MIN_BASIS = 300      # minutos com a medida
SHRINK = 600         # minutos da média da função somados às medidas novas (as de player_metric já vêm tratadas)
MIN_GROUP = 5

FIELD = ("cb", "fb", "dm", "b2b", "am", "w", "st")
ATT = ("am", "w", "st")
NOT_CB = tuple(r for r in FIELD if r != "cb")   # "Criativo" num zagueiro seria só passar um pouco dos outros zagueiros

# chave: (nome, frase, funções, {medida: peso}, medida obrigatória)
TRAITS: dict[str, tuple] = {
    "profundidade": ("Ataca a profundidade", "Corre nas costas da defesa (indício: impedimentos e contra-ataques)", ("w", "st"),
                     {"offsides90": .7, "fast_shots90": .3}, "offsides90"),
    "area": ("Presença de área", "Recebe e finaliza muito dentro da área", ("b2b", *ATT),
             {"touches_box90": .6, "box_shots90": .4}, None),
    "finaliza": ("Finaliza muito", "Busca o chute mais que os outros da função", NOT_CB, {"shots90": .6, "npxg90": .4}, None),
    "chute_fora": ("Chuta de fora", "Arrisca de fora da área", NOT_CB, {"out_shots90": 1}, None),
    "criativo": ("Criativo", "Cria chances para os companheiros", NOT_CB,
                 {"key_passes90": .5, "sca_open90": .2, "xag90": .2, "through90": .1}, None),
    "passador": ("Passador", "Participa muito da construção, com passes para a frente", FIELD,
                 {"passes90": .6, "prog_passes90": .4}, None),
    "bola_longa": ("Bola longa", "Acerta muitos lançamentos", ("cb", "fb", "dm", "b2b", "am"), {"long_balls90": 1}, None),
    "cruzador": ("Cruzador", "Cruza muito para a área", ("fb", "b2b", "am", "w"), {"crosses90": 1}, None),
    "driblador": ("Driblador", "Vai para cima e passa pelo marcador", NOT_CB, {"dribbles90": .7, "dribble_pct": .3}, None),
    "conduz": ("Conduz a bola", "Leva o time à frente com a bola no pé", FIELD,
               {"prog_carries90": .4, "carries_final3_90": .4, "carries_box90": .2}, None),
    "aereo": ("Forte pelo alto", "Disputa e ganha muitas bolas aéreas", FIELD, {"aerials_won90": .6, "aerial_pct": .4}, None),
    "ladrao": ("Ladrão de bolas", "Desarma e intercepta muito", FIELD, {"tackles90": .5, "interceptions90": .5}, None),
    "protege": ("Protege a área", "Corta e bloqueia muito perto do gol", ("cb", "fb", "dm"),
                {"clearances90": .6, "blocks90": .4}, "clearances90"),
    "sofre_falta": ("Sofre muitas faltas", "Costuma ser parado com falta", FIELD, {"fouls_drawn90": 1}, None),
    "faz_falta": ("Faz muitas faltas", "Joga no limite do contato", FIELD, {"fouls_committed90": 1}, None),
    "gk_libero": ("Goleiro-líbero", "Sai da área para cortar", ("gk",), {"gk_sweeper90": 1}, None),
    "gk_alto": ("Sai do gol no alto", "Busca as bolas aéreas", ("gk",), {"gk_claims90": 1}, None),
    "gk_pes": ("Joga com os pés", "Participa muito da saída de bola", ("gk",), {"passes90": 1}, None),
    "gk_lanca": ("Lança longo", "Prefere a reposição longa", ("gk",), {"gk_launch_pct": 1}, None),
}

# fraquezas: (nome, funções, {medida: peso}); peso negativo = o ruim é ter pouco
WEAK: dict[str, tuple] = {
    "f_aereo": ("Fraco pelo alto", ("cb", "fb", "dm", "st"), {"aerial_pct": -.6, "aerials_won90": -.4}),
    "f_duelos": ("Perde muitos duelos", FIELD, {"duel_pct": -1}),
    "f_driblado": ("É muito driblado", ("cb", "fb", "dm", "b2b"), {"dribbled_past90": 1}),
    "f_desarme": ("Rouba poucas bolas", ("fb", "dm", "b2b"), {"tackles90": -.5, "interceptions90": -.5}),
    "f_perde_bola": ("Perde muito a bola", FIELD, {"loss_pct": .5, "losses90": .5}),
    "f_drible": ("Erra muitos dribles", ("b2b", *ATT), {"dribble_pct": -1}),
    "f_cria": ("Cria pouco", ("b2b", "am", "w"), {"key_passes90": -.5, "sca_open90": -.2, "xag90": -.3}),
    "f_construcao": ("Participa pouco da construção", ("dm", "b2b", "am"), {"passes90": -.6, "prog_passes90": -.4}),
    "f_chuta": ("Finaliza pouco", ("w", "st"), {"shots90": -.6, "npxg90": -.4}),
    "f_pontaria": ("Finaliza mal", ATT, {"goals_xg90": -.5, "shot_on_pct": -.5}),
    "f_cartoes": ("Leva muitos cartões", FIELD, {"cards90": 1}),
    "gk_f_defesa": ("Defende menos que o esperado", ("gk",), {"gk_prevented90": -.6, "save_pct": -.4}),
    "gk_f_alto": ("Inseguro no alto", ("gk",), {"gk_claim_pct": -1}),
}

# medidas que não estão em mart.player_metric: calculadas aqui, das tabelas por jogo
EXTRA = {"offsides90", "fast_shots90", "touches_box90", "box_shots90", "out_shots90", "through90", "long_balls90",
         "crosses90", "carries_box90", "gk_claims90", "gk_launch_pct", "loss_pct"}

# tudo o que é medido: (funções, {medida: peso}, medida obrigatória)
RULES = {**{k: (t[2], t[3], t[4]) for k, t in TRAITS.items()}, **{k: (t[1], t[2], None) for k, t in WEAK.items()}}


def ranks(vals: list[float]) -> list[float]:
    """Percentil (0 a 100) de cada valor na lista, com empate no meio."""
    import bisect
    s, n = sorted(vals), len(vals)
    if n < 2:
        return [50.0] * n
    return [100 * (bisect.bisect_left(s, v) + bisect.bisect_right(s, v) - 1) / 2 / (n - 1) for v in vals]


def _load(conn: psycopg.Connection) -> tuple[dict, dict]:
    """({(jogador, competição, temporada): função}, {chave: {medida: (valor, valor tratado)}})"""
    roles = {(p, c, s): g for p, c, s, g in conn.execute(
        """SELECT player_id, competition_id, season, position_group
           FROM mart.player_group JOIN mart.player_season USING (player_id, competition_id, season)
           WHERE position_group = ANY(%s)
             AND minutes >= (SELECT value::int FROM etl.setting WHERE key = 'min_minutes')""", (["gk", *FIELD],))}
    feats: dict = defaultdict(dict)
    used = sorted({m for _, ws, _ in RULES.values() for m in ws} - EXTRA)
    for p, c, s, m, v, vm in conn.execute(
            """SELECT player_id, competition_id, season, metric, value, value_model FROM mart.player_metric
               WHERE metric = ANY(%s) AND minutes >= %s AND value_model IS NOT NULL""", (used, MIN_BASIS)):
        if (p, c, s) in roles:
            feats[(p, c, s)][m] = (v, vm)
    raw: dict = defaultdict(dict)        # {medida: {chave: (valor, peso em minutos)}}

    def per90(cols: tuple, rows) -> None:
        # linhas: (jogador, competição, temporada, soma, minutos, soma, minutos, ...)
        for p, c, s, *vals in rows:
            if (p, c, s) not in roles:
                continue
            for m, tot, mins in zip(cols, vals[::2], vals[1::2]):
                if tot is not None and mins and mins >= MIN_BASIS:
                    raw[m][(p, c, s)] = (float(tot) * 90 / float(mins), float(mins))

    per90(("crosses90", "through90", "carries_box90", "gk_claims90"), conn.execute(
        """SELECT a.player_id, f.competition_id, f.season,
                  sum(crosses), sum(minutes) FILTER (WHERE crosses IS NOT NULL),
                  sum(through_balls), sum(minutes) FILTER (WHERE through_balls IS NOT NULL),
                  sum(carries_box), sum(minutes) FILTER (WHERE carries_box IS NOT NULL),
                  sum(gk_claims), sum(minutes) FILTER (WHERE gk_claims IS NOT NULL)
           FROM core.player_match_advanced a JOIN core.fixture f USING (fixture_id)
           WHERE a.minutes > 0 GROUP BY 1, 2, 3"""))
    per90(("offsides90", "touches_box90", "long_balls90"), conn.execute(
        """SELECT d.player_id, f.competition_id, f.season,
                  sum(offsides), sum(a.minutes) FILTER (WHERE offsides IS NOT NULL),
                  sum(touches_box), sum(a.minutes) FILTER (WHERE touches_box IS NOT NULL),
                  sum(long_balls), sum(a.minutes) FILTER (WHERE long_balls IS NOT NULL)
           FROM core.player_match_detail d JOIN core.player_match_advanced a USING (fixture_id, player_id)
           JOIN core.fixture f USING (fixture_id) WHERE a.minutes > 0 GROUP BY 1, 2, 3"""))
    per90(("box_shots90", "out_shots90", "fast_shots90"), conn.execute(
        """WITH sh AS (
             SELECT s.player_id, f.competition_id, f.season, count(*) FILTER (WHERE inside_box) AS box,
                    count(*) FILTER (WHERE NOT inside_box) AS outside, count(*) FILTER (WHERE situation = 'FastBreak') AS fast
             FROM core.match_shot s JOIN core.fixture f USING (fixture_id)
             WHERE s.player_id IS NOT NULL AND NOT s.penalty AND NOT s.own_goal AND s.situation IS DISTINCT FROM 'FreeKick'
             GROUP BY 1, 2, 3)
           SELECT m.player_id, m.competition_id, m.season, coalesce(box, 0), shot_minutes, coalesce(outside, 0), shot_minutes,
                  coalesce(fast, 0), shot_minutes
           FROM mart.player_shooting m LEFT JOIN sh USING (player_id, competition_id, season)"""))
    for p, c, s, launches, dist, mins in conn.execute(
            """SELECT a.player_id, f.competition_id, f.season, sum(gk_launches), sum(gk_distributions), sum(minutes)
               FROM core.player_match_advanced a JOIN core.fixture f USING (fixture_id)
               WHERE gk_launches IS NOT NULL AND gk_distributions > 0 AND a.minutes > 0 GROUP BY 1, 2, 3"""):
        if roles.get((p, c, s)) == "gk" and mins >= MIN_BASIS:
            raw["gk_launch_pct"][(p, c, s)] = (min(1.0, float(launches) / float(dist)), float(mins))
    for p, c, s, losses, actions, mins in conn.execute(
            """SELECT a.player_id, f.competition_id, f.season, sum(coalesce(miscontrols, 0) + coalesce(dispossessed, 0)),
                      sum(actions), sum(minutes)
               FROM core.player_match_advanced a JOIN core.fixture f USING (fixture_id)
               WHERE sca_dead IS NOT NULL AND actions > 0 AND a.minutes > 0 GROUP BY 1, 2, 3"""):
        if (p, c, s) in roles and mins >= MIN_BASIS:
            raw["loss_pct"][(p, c, s)] = (min(1.0, float(losses) / float(actions)), float(mins))
    for m, vals in raw.items():          # puxa para a média da função, liga e temporada
        tot: dict = defaultdict(lambda: [0.0, 0.0])
        for k, (v, w) in vals.items():
            t = tot[(roles[k], k[1], k[2])]
            t[0] += v * w
            t[1] += w
        for k, (v, w) in vals.items():
            t = tot[(roles[k], k[1], k[2])]
            feats[k][m] = (v, (v * w + t[0] / t[1] * SHRINK) / (w + SHRINK))
    return roles, feats


def score(roles: dict, feats: dict) -> dict:
    """{(chave, característica): (percentil, [[medida, valor, média da função], ...])} de todos os avaliados."""
    groups: dict = defaultdict(list)
    for k, g in roles.items():
        groups[(k[2], g)].append(k)
    out = {}
    for (_, role), keys in groups.items():
        pct: dict = {}
        mean: dict = {}
        for m in {m for rs, ws, _ in RULES.values() if role in rs for m in ws}:
            have = [k for k in keys if m in feats.get(k, {})]
            if len(have) < MIN_GROUP:
                continue
            pct[m] = dict(zip(have, ranks([feats[k][m][1] for k in have])))
            mean[m] = sum(feats[k][m][0] for k in have) / len(have)
        for name, (rs, ws, need) in RULES.items():
            if role not in rs:
                continue
            idx, total = {}, sum(map(abs, ws.values()))

            def side(m: str, k: tuple, w: float) -> float:       # percentil no sentido da característica
                return pct[m][k] if w > 0 else 100 - pct[m][k]

            for k in keys:
                got = {m: w for m, w in ws.items() if k in pct.get(m, {})}
                if sum(map(abs, got.values())) < MIN_COVER * total or (need and need not in got):
                    continue
                idx[k] = sum(abs(w) * side(m, k, w) for m, w in got.items()) / sum(map(abs, got.values()))
            if len(idx) < MIN_GROUP:
                continue
            for k, p in zip(idx, ranks(list(idx.values()))):
                # as medidas em que ele mais passa da função vêm primeiro
                ev = sorted((m for m, w in ws.items() if k in pct.get(m, {}) and side(m, k, w) >= 60
                             and (feats[k][m][0] - mean[m]) * w > 0), key=lambda m: -abs(ws[m]) * side(m, k, ws[m]))
                out[(k, name)] = (p, [[m, round(feats[k][m][0], 3), round(mean[m], 3)] for m in ev[:2]])
    return out


def stability(roles: dict, scored: dict) -> dict:
    """Por característica: correlação do percentil de um ano para o outro (mesmo jogador, competição e função) e
    quantos dos que a tinham continuaram tendo (o acaso daria 100 − SHOW_PCT)."""
    pairs: dict = defaultdict(list)
    for ((p, c, s), name), (v, _) in scored.items():
        nxt = scored.get(((p, c, s + 1), name))
        if nxt and roles[(p, c, s)] == roles[(p, c, s + 1)]:
            pairs[name].append((v, nxt[0]))
    res = {}
    for name in RULES:
        ps = pairs.get(name, [])
        r = kept = None
        if len(ps) >= 3:
            mx, my = (sum(x[i] for x in ps) / len(ps) for i in (0, 1))
            sxx, syy = sum((a - mx) ** 2 for a, _ in ps), sum((b - my) ** 2 for _, b in ps)
            r = round(sum((a - mx) * (b - my) for a, b in ps) / (sxx * syy) ** .5, 3) if sxx and syy else None
            had = [b for a, b in ps if a >= SHOW_PCT]
            kept = round(100 * sum(b >= SHOW_PCT for b in had) / len(had)) if had else None
        # sem pares para testar (base pequena): publica; com pares, precisa se repetir
        res[name] = {"pares": len(ps), "corr": r, "mantem_pct": kept,
                     "publica": len(ps) < MIN_PAIRS or (r is not None and r >= MIN_STABLE)}
    return res


def run(conn: psycopg.Connection) -> dict:
    roles, feats = _load(conn)
    scored = score(roles, feats)
    test = stability(roles, scored)
    rows = [(*k, name, round(p, 1), Jsonb(ev)) for (k, name), (p, ev) in scored.items()
            if p >= SHOW_PCT and ev and test[name]["publica"]]
    with conn.transaction():
        conn.execute("DELETE FROM mart.player_trait")
        with conn.cursor() as cur:
            cur.executemany("""INSERT INTO mart.player_trait (player_id, competition_id, season, trait, pct, evidence)
                               VALUES (%s, %s, %s, %s, %s, %s)""", rows)
        conn.execute("""INSERT INTO etl.setting (key, value, note)
                        VALUES ('trait_test', %s, 'características de jogo e fraquezas: repetição de um ano para o outro (traits.py)')
                        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value""", (json.dumps(test, ensure_ascii=False),))
    log.info("características de jogo: %s em %s temporadas de jogador; %s", len(rows), len(roles), test)
    return {"rows": len(rows), "evaluated": len(roles), "test": test}

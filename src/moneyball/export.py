"""Exporta as views do mart para o JSON que a página lê (site/data.json)."""
from __future__ import annotations

import json
import re
from collections import defaultdict
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

import psycopg

from .traits import TRAITS, WEAK


def _plain(v):
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    return v


def team_style(conn: psycopg.Connection) -> dict:
    """"comp|temporada|time" -> [jogos com xG, xG pró/jogo, xG contra/jogo, jogos PitchAPI, posse %, field tilt %,
    PPDA, recuperações altas/jogo, entradas na área/jogo]. xG do time: API-Football; o resto: PitchAPI."""
    num = lambda v, d=2: None if v is None else round(float(v), d)
    out = {}
    for comp, season, name, n, xgf, xga in conn.execute(
            """SELECT f.competition_id, f.season, t.name, count(*), avg(a.xg), avg(b.xg)
               FROM core.fixture_team_stats a
               JOIN core.fixture_team_stats b ON b.fixture_id = a.fixture_id AND b.team_id <> a.team_id
               JOIN core.fixture f ON f.fixture_id = a.fixture_id JOIN core.team t ON t.team_id = a.team_id
               JOIN core.competition c ON c.competition_id = f.competition_id AND c.kind IS DISTINCT FROM 'Cup'
               WHERE a.xg IS NOT NULL AND b.xg IS NOT NULL AND f.status IN ('FT', 'AET', 'PEN')
               GROUP BY 1, 2, 3"""):
        out[f"{comp}|{season}|{name}"] = [n, num(xgf), num(xga), 0, None, None, None, None, None]
    for comp, season, name, n, pos, tilt, ppda, ht, box in conn.execute(
            """SELECT s.competition_id, s.season, t.name, s.matches, s.possession, s.field_tilt, s.ppda,
                      s.high_turnovers, s.box_entries
               FROM mart.team_season_style s JOIN core.team t USING (team_id)"""):
        row = out.setdefault(f"{comp}|{season}|{name}", [0, None, None, 0, None, None, None, None, None])
        row[3:] = [n, num(pos, 1), num(tilt, 1), num(ppda, 1), num(ht, 1), num(box, 1)]
    return out


def build(conn: psycopg.Connection, refresh: bool = True) -> dict:
    if refresh:  # pega mudanças manuais (pesos, nível de liga, perfis) feitas depois da última carga
        from . import db
        db.refresh_mart(conn)
    comps = conn.execute("""SELECT DISTINCT pc.competition_id, pc.competition, pc.season, cl.strength, cl.rating, cl.note,
                                   x.external_id, cl.country, cs.strength_prior, cs.strength_movers, cs.movers, cs.strength_full,
                                   cl.strength_attack, cl.strength_other
                            FROM mart.player_card pc
                            JOIN mart.competition_level cl USING (competition_id)
                            LEFT JOIN core.external_id x ON x.source = 'api_football' AND x.entity = 'competition'
                                                        AND x.internal_id = pc.competition_id
                            LEFT JOIN mart.competition_strength cs ON cs.source = x.source AND cs.external_id = x.external_id
                            ORDER BY pc.season DESC, x.external_id, pc.competition""").fetchall()
    skills = conn.execute("""SELECT d.skill, d.label_pt, d.applies, array_agg(m.metric ORDER BY m.weight DESC)
                             FROM mart.skill_def d JOIN mart.skill_metric m USING (skill)
                             GROUP BY d.skill, d.label_pt, d.applies, d.sort ORDER BY d.sort""").fetchall()
    metrics = conn.execute("SELECT metric, label_pt, direction, kind FROM mart.metric_def ORDER BY metric").fetchall()
    weights: dict[str, list] = {}
    for profile, metric, weight in conn.execute("SELECT profile, metric, weight FROM mart.profile_weight ORDER BY profile, weight DESC, metric"):
        if float(weight) > 0:   # peso 0: métrica tirada do score (teste de estilo, weights.py)
            weights.setdefault(profile, []).append([metric, float(weight)])
    settings = dict(conn.execute("SELECT key, value FROM etl.setting").fetchall())
    # score só a partir da minutagem em que ele se mostrou confiável (predict.py); abaixo, só as estatísticas
    show_min = min(int(float(settings.get("score_show_minutes", 450))), int(settings.get("min_minutes", 450)))
    cup_weight = (json.loads(settings.get("level_fit") or "{}").get("cup") or {}).get("peso") or 0
    last_run = conn.execute("""SELECT finished_at, status FROM etl.load_run WHERE status IN ('ok', 'failed')
                               ORDER BY run_id DESC LIMIT 1""").fetchone()

    # só quem entrou em campo: inscritos sem minuto não têm o que mostrar e pesariam no arquivo
    cur = conn.execute("SELECT * FROM mart.player_card WHERE minutes > 0 ORDER BY competition_id, season, player_id")
    cols = [d.name for d in cur.description]
    players = {}
    base_scores = {}
    for row in cur:
        r = dict(zip(cols, map(_plain, row)))
        if r.get("blended"):
            base_scores[(r["player_id"], r["competition_id"], r["season"])] = [r["score_adj_base"], r["score_base"],
                                                                               r["score_country_base"]]
        players[(r["player_id"], r["competition_id"], r["season"])] = {
            "id": r["player_id"], "comp": r["competition_id"], "season": r["season"],
            "name": r["name"], "team": r["team"], "teams": r["teams"], "nat": r["nationality"], "age": r["age"],
            "photo": r["photo_url"], "pos": r["position"], "group": r["position_group"], "manual": r["group_is_manual"],
            "groupSrc": r["group_source"], "roleStarts": r["role_starts"], "roleShare": r["role_share"],
            "roles": r["role_detail"],
            "apps": r["appearances"], "mins": r["minutes"], "rating": r["rating"],
            **({"score": r["score"], "coverage": r["coverage"], "rel": r["reliability"], "scoreAdj": r["score_adj"],
                "scoreCountry": r["score_country"]} if (r["minutes"] or 0) >= show_min else
               {"score": None, "coverage": None, "rel": None, "scoreAdj": None, "scoreCountry": None}),
            "wage": r["wage_annual"], "wageCur": r["wage_currency"], "wageVerified": r["wage_verified"],
            "value": r["market_value"], "valueCur": r["market_value_currency"],
            "height": r["height_cm"], "weight": r["weight_kg"], "birth": r["birth_date"],
            "m": {}, "sk": {},
        }
    num = lambda v: None if v is None else float(v)  # noqa: E731
    # score pela função de cada jogo: blocos [função, minutos, jogos, mundo, liga, país, {métrica do perfil da
    # função: [valor, pct liga, pct mundo, pct país]}]; o ranking por função usa o bloco no lugar da temporada
    blend_on = settings.get("role_blend") == "1"
    role_m = defaultdict(dict)
    for pid, comp, season, role, metric, v, pl, pw, pc in conn.execute(
            """SELECT rm.player_id, rm.competition_id, rm.season, rm.role, rm.metric, rm.value, rm.percentile,
                      rm.percentile_adj, rm.percentile_country
               FROM mart.player_role_metric rm
               JOIN mart.profile_weight w ON w.profile = rm.role AND w.metric = rm.metric AND w.weight > 0"""):
        if v is not None:
            role_m[(pid, comp, season, role)][metric] = [round(float(v), 3), num(pl), num(pw), num(pc)]
    for pid, comp, season, role, mins, matches, sc, sa, sco in conn.execute(
            """SELECT player_id, competition_id, season, role, minutes, matches, score, score_adj, score_country
               FROM mart.player_role_score rs
               WHERE EXISTS (SELECT 1 FROM mart.player_role_blend b WHERE b.player_id = rs.player_id
                             AND b.competition_id = rs.competition_id AND b.season = rs.season)
               ORDER BY minutes DESC"""):
        p = players.get((pid, comp, season))
        if p is not None and p["scoreAdj"] is not None:
            p.setdefault("rs", []).append([role, mins, matches, num(sa), num(sc), num(sco),
                                           role_m.get((pid, comp, season, role), {})])
    if blend_on:
        for p in players.values():
            if p.get("rs"):
                key = (p["id"], p["comp"], p["season"])
                p["base"] = base_scores.get(key)
    for pid, comp, season, metric, value, pct, pct_adj, pct_country in conn.execute(
            """SELECT pp.player_id, pp.competition_id, pp.season, pp.metric, pp.value, pp.percentile, pa.percentile_adj,
                      pc.percentile_country
               FROM mart.player_percentile pp
               LEFT JOIN mart.player_metric_adj pa USING (player_id, competition_id, season, metric)
               LEFT JOIN mart.player_metric_country pc USING (player_id, competition_id, season, metric)"""):
        p = players.get((pid, comp, season))
        if p is not None:
            # [valor, percentil na liga, percentil no mundo (todas as ligas, ajustado), percentil no país (ajustado)]
            p["m"][metric] = ([round(float(value), 3), num(pct), num(pct_adj), num(pct_country)]
                              if p["mins"] >= show_min else [round(float(value), 3), None, None, None])
    # nível do jogador (level.py): passa a ser o score; o da temporada vai para ss = [liga, país, mundo] e
    # lv = [nível σ, temporadas, minutos, peso da temporada atual, desvio mundo, liga, país, força dos adversários]
    # nível por função: o da função principal vira o score; rl = {função: [mundo, liga, país, minutos nela]}
    lvl_role = defaultdict(dict)
    for row in conn.execute(
            """SELECT player_id, competition_id, season, score::float, score_country::float, score_adj::float, level,
                      seasons, minutes_used, weight_current, sd_world, sd_league, sd_country, schedule, role,
                      minutes_role
               FROM mart.player_level"""):
        lvl_role[(row[0], row[1], row[2])][row[14]] = row
    unc_season, unc_level = {}, {}
    for pid, comp, season, role, sh, sw, lh, lw in conn.execute(
            """SELECT player_id, competition_id, season, role, season_hw, season_hw_world, level_hw, level_hw_world
               FROM mart.player_uncertainty"""):
        if role:
            unc_level.setdefault((pid, comp, season), {})[role] = [
                None if lh is None else int(round(float(lh))),
                None if lw is None else int(round(float(lw)))]
        else:
            unc_season[(pid, comp, season)] = [
                None if sh is None else int(round(float(sh))),
                None if sw is None else int(round(float(sw)))]
    lvl_by = {}
    for key, p in players.items():
        by_role = lvl_role.get(key, {})
        lv = by_role.get(p["group"])
        if lv:
            lvl_by[key] = lv
        if p.get("scoreAdj") is None:
            continue
        p["ss"] = [p["score"], p["scoreCountry"], p["scoreAdj"]]
        if len(by_role) > 1:
            p["rl"] = {r: [x[5], x[3], x[4], x[15]] for r, x in by_role.items()}
        if lv:
            p["score"], p["scoreCountry"], p["scoreAdj"] = lv[3], lv[4], lv[5]
            r3 = lambda v, n=3: None if v is None else round(float(v), n)
            p["lv"] = [r3(lv[6], 2), lv[7], lv[8], r3(lv[9]), r3(lv[10]), r3(lv[11]), r3(lv[12]), r3(lv[13], 2)]
        ci = unc_season.get(key)
        if ci:
            p["ci"] = ci
        lci = unc_level.get(key)
        if lci:
            p["lci"] = lci
    # cobertura das métricas avançadas (PitchAPI): [minutos, jogos] dos jogos com análise
    for pid, comp, season, amin, amatch in conn.execute(
            "SELECT player_id, competition_id, season, adv_minutes, adv_matches FROM mart.player_advanced"):
        p = players.get((pid, comp, season))
        if p is not None and amin:
            p["adv"] = [int(amin), int(amatch)]
    # falhas graves (PitchAPI): [minutos, jogos, erros que levaram a gol, pênaltis cometidos, gols contra]
    for pid, comp, season, *vals in conn.execute(
            """SELECT player_id, competition_id, season, minutes, matches, errors_goal, pens_conceded, own_goals
               FROM mart.player_detail"""):
        p = players.get((pid, comp, season))
        if p is not None:
            p["flt"] = [int(v) for v in vals]
    # características de jogo (tr) e fraquezas (wk), de traits.py, do maior percentil para o menor: [chave, percentil] (as medidas ficam no banco)
    for pid, comp, season, trait, tpct in conn.execute(
            """SELECT player_id, competition_id, season, trait, pct FROM mart.player_trait
               ORDER BY pct DESC, trait"""):
        p = players.get((pid, comp, season))
        if p is not None:
            p.setdefault("wk" if trait in WEAK else "tr", []).append([trait, _int(tpct)])
    # valor de mercado (fim da temporada) e valor pela produção; o segundo só onde o score aparece
    for (pid, comp, season, v, vd, fair, world, ratio, est, ed, off, od, lo, hi, bf, bd, bfrom, bk, bs,
         ppct, pexp, pn, bpct, bexp) in conn.execute(
            """SELECT player_id, competition_id, season, value_eur, value_date, fair_eur, fair_world_eur, ratio,
                      est_eur, est_date, official_eur, official_date, est_lo_eur, est_hi_eur,
                      buy_fee_eur, buy_date, buy_from, buy_kind, buy_source,
                      price_pct, price_expected, price_peers, buy_pct, buy_expected
               FROM mart.player_value"""):
        p = players.get((pid, comp, season))
        if p is not None:
            shown = p["mins"] >= show_min and p.get("scoreAdj") is not None
            p["val"] = [v, _plain(vd), fair if shown else None, world if shown else None,
                        round(float(ratio), 2) if shown and ratio is not None else None]
            if est:   # temporada em andamento com valor oficial antigo: estimativa de hoje (value.py)
                p["val"] += [est, _plain(ed), off, _plain(od), lo, hi]
            if shown and (ppct is not None or bpct is not None):
                # produção pelo preço (value.py): [percentil, score esperado no preço, vizinhos,
                #                                  percentil pelo valor pago, esperado pelo valor pago]
                p["vp"] = [num(ppct), num(pexp), pn, num(bpct), num(bexp)]
            if bk:    # a contratação que trouxe o jogador ao time da temporada
                p["buy"] = [bf, _plain(bd), bfrom, bk, bs]
    for pid, comp, season, gls, ast in conn.execute(
            "SELECT player_id, competition_id, season, goals, assists FROM mart.player_season"):
        p = players.get((pid, comp, season))
        if p is not None:
            p["gls"], p["ast"] = gls, ast
    for pid, comp, season, skill, own, adj, ctry in conn.execute(
            "SELECT player_id, competition_id, season, skill, own_level, adj_level, country_level FROM mart.player_skill"):
        p = players.get((pid, comp, season))
        if p is not None and p["mins"] >= show_min:
            # [percentil na liga, no mundo, no país]
            p["sk"][skill] = [num(own), num(adj), num(ctry)]

    # médias de cada skill, na escala do mundo, dos que têm o mínimo de minutos na mesma função e temporada:
    # por liga, por país e no mundo todo. O perfil compara o jogador com elas.
    sk_order = [r[0] for r in skills]
    bench: dict = {}
    for season, group, skill, comp, country, level, avg, n in conn.execute(
            """SELECT s.season, s.position_group, s.skill, s.competition_id, c.country,
                      GROUPING(s.competition_id, c.country), avg(s.adj_level), count(*)
               FROM mart.player_skill s JOIN core.competition c USING (competition_id)
               WHERE s.eligible AND s.adj_level IS NOT NULL
               GROUP BY GROUPING SETS ((s.season, s.position_group, s.skill),
                                       (s.season, s.position_group, s.skill, c.country),
                                       (s.season, s.position_group, s.skill, s.competition_id))"""):
        g = bench.setdefault(str(season), {}).setdefault(group, {"w": None, "c": {}, "l": {}})
        if level == 3:
            slot = g["w"] = g["w"] or {"v": [None] * len(sk_order), "n": 0}
        elif level == 2:
            slot = g["c"].setdefault(country, {"v": [None] * len(sk_order), "n": 0})
        else:
            slot = g["l"].setdefault(str(comp), {"v": [None] * len(sk_order), "n": 0})
        slot["v"][sk_order.index(skill)] = round(float(avg), 1)
        slot["n"] = max(slot["n"], n)

    # carreira: uma linha por temporada × competição × time (quem trocou de time no ano tem duas)
    ids = {k[0] for k in players}
    career: dict[int, list] = {}
    for pid, season, comp, team, apps, mins, gls, ast, rating in conn.execute(
            """SELECT st.player_id, st.season, st.competition_id, t.name, st.appearances, st.minutes, st.goals,
                      st.assists, st.rating
               FROM core.player_season_stats st JOIN core.team t USING (team_id)
               WHERE st.source = 'api_football' AND st.minutes > 0
               ORDER BY st.player_id, st.season, st.minutes DESC"""):
        if pid in ids:
            career.setdefault(pid, []).append([season, comp, team, apps, mins, gls, ast, num(rating) and round(num(rating), 2)])
    # histórico de score por temporada (todas as competições do ano juntas, ponderadas pelos minutos)
    hist: dict[int, list] = {}
    hr_rows: dict[int, list] = defaultdict(list)
    for pid, season, mins, adj, own, group, comp, team, ctry, rel in conn.execute(
            """SELECT ss.player_id, ss.season, ss.minutes, ss.score_adj, ss.score_own, ss.position_group,
                      ss.main_competition_id, t.name, ss.score_country, ss.reliability
               FROM mart.player_season_score ss LEFT JOIN core.team t ON t.team_id = ss.main_team_id
               WHERE ss.minutes > 0 ORDER BY ss.player_id, ss.season"""):
        if pid in ids:
            # [temporada, mundo, liga, minutos, função, competição, time, país, confiabilidade] (nível)
            shown = mins >= show_min
            # o score de cada temporada é o nível (histórico do jogador até ali); sem nível, o da temporada
            lv = lvl_by.get((pid, comp, season))
            if lv:
                adj, own, ctry = lv[5], lv[3], lv[4]
            hist.setdefault(pid, []).append([season, num(adj) if shown else None, num(own) if shown else None, int(mins),
                                             group, comp, team, num(ctry) if shown else None, num(rel) if shown else None])
            # quem já jogou em mais de uma função: o score de cada temporada em cada função (o perfil troca pelo seletor)
            for role, x in lvl_role.get((pid, comp, season), {}).items():
                if shown:
                    hr_rows[pid].append((season, role, x[5], x[3], x[4], x[15]))

    hr: dict[int, dict] = {}   # {jogador: {função: [[temporada, mundo, liga, país, minutos na função]]}}
    for pid, rows_ in hr_rows.items():
        if len({r[1] for r in rows_}) > 1:
            for season, role, a, l, c, m in rows_:
                hr.setdefault(pid, {}).setdefault(role, []).append([season, a, l, c, m])

    return {
        "generatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "hr": hr,
        "lastLoad": {"at": _plain(last_run[0]), "status": last_run[1]} if last_run else None,
        "market": _market_info(conn),
        "traits": {k: t[0] for k, t in (TRAITS | WEAK).items()},
        "settings": {"minMinutes": int(settings.get("min_minutes", 450)),
                     "levelScale": float(settings.get("level_scale", 1)),
                     "levelScaleAttack": float(settings.get("level_scale_attack", settings.get("level_scale", 1))),
                     "levelScaleOther": float(settings.get("level_scale_other", settings.get("level_scale", 1))),
                     "goalsXgShare": float(settings.get("goals_xg_share", 0)),
                     "moversPrior": float(settings.get("movers_prior", 40)),
                     "scoreMinMinutes": show_min,
                     "cupWeight": cup_weight,
                     "roleBlend": settings.get("role_blend") == "1",
                     "scoreMethod": "pct" if settings.get("score_method") == "pct" else "z",
                     "valueMinMinutes": int(settings.get("value_min_minutes") or 900)},
        "competitions": [{"id": c, "name": n, "season": s, "strength": float(st), "rating": num(rt), "note": nt,
                          "ext": ext, "country": country, "prior": num(sp), "measured": num(sm), "movers": mv, "full": num(sf),
                          "attack": num(sa), "other": num(so)}
                         for c, n, s, st, rt, nt, ext, country, sp, sm, mv, sf, sa, so in comps],
        "skills": [{"key": k, "label": l, "applies": a, "metrics": list(ms)} for k, l, a, ms in skills],
        "metrics": [{"key": m, "label": l, "dir": d, "kind": k} for m, l, d, k in metrics],
        "weights": weights,
        "players": list(players.values()),
        "validation": [{"variant": v, "label": l, "train": t, "test": ts, "teams": n, "corr": num(c)}
                       for v, l, t, ts, n, c in conn.execute(
                           """SELECT variant, label, train_seasons, test_season, teams, corr FROM mart.score_validation
                              ORDER BY array_position(ARRAY['manual_com_nota', 'manual', 'ajustado', 'nota_api'], variant)""")],
        "predictive": [{"key": k, "label": l, "n": n, "value": num(v), "baseline": num(b), "baselineLabel": bl,
                        "extra": ex}
                       for k, l, n, v, b, bl, ex in conn.execute(
                           """SELECT check_key, label, n, value, baseline, baseline_label, extra FROM mart.predictive_check
                              ORDER BY array_position(ARRAY['ano_a_ano', 'trocou_liga', 'times', 'poucos_minutos'], check_key)""")],
        "teamStyle": team_style(conn),
        "career": career,
        "hist": hist,
        "bench": bench,
    }


PHOTO = re.compile(r"^https://media\.api-sports\.io/football/players/(\d+)\.png$")
KEEP = {"id", "comp", "season", "mins"}


def _int(v):
    return None if v is None else int(round(v))


def _market_info(conn) -> dict:
    """Câmbio, data do último valor de mercado e os modelos de valor pela produção (para a dispersão)."""
    fx = conn.execute("SELECT rate_date, brl FROM core.fx_rate WHERE currency = 'EUR' ORDER BY rate_date DESC LIMIT 1").fetchone()
    last = conn.execute("SELECT max(value_date) FROM core.market_value").fetchone()[0]
    linked = conn.execute("SELECT count(*) FROM core.external_id WHERE source = 'transfermarkt' AND entity = 'player'").fetchone()[0]
    models = {}
    for g, kind, n, r2, coef in conn.execute("SELECT position_group, kind, n, r2, coef FROM mart.value_model"):
        models.setdefault(g, {})[kind] = {"n": n, "r2": float(r2), **coef}
    bt = conn.execute("SELECT value, baseline, extra FROM mart.predictive_check WHERE check_key = 'valor_estimado'").fetchone()
    return {"eurBrl": float(fx[1]) if fx else None, "fxDate": _plain(fx[0]) if fx else None,
            "estimate": {"err": float(bt[0]), "errRepeat": float(bt[1]), **{k: bt[2].get(k) for k in
                         ("publicado", "temporadas_teste", "n_teste", "estimados", "cobertura_faixa_bruta",
                                                        "erro_mediano_saltos", "rmse_modelo", "rmse_repetir")}} if bt else None,
            "lastValue": _plain(last), "linked": linked, "models": models,
            "source": "Transfermarkt (base aberta dcaribou/transfermarkt-datasets, CC0)"}


def pack(data: dict, local_photos: set[str] | None = None) -> dict:
    """Versão enxuta para a página (o arquivo passa de 20 MB com seis ligas e cinco temporadas):
    métricas e skills viram listas na ordem de "metrics"/"skills" (sem repetir o nome em cada jogador),
    percentis e níveis viram inteiros, campos vazios somem e a foto padrão da API vira só o número.
    A página desfaz isso ao carregar (unpack em app.js; unpack abaixo é o espelho, usado nos testes)."""
    mk = [m["key"] for m in data["metrics"]]
    sk = [k["key"] for k in data["skills"]]
    out = []
    for p in data["players"]:
        q = {k: v for k, v in p.items() if k in KEEP or (v is not None and v is not False and k not in ("m", "sk", "photo"))}
        q["m"] = [None if k not in p["m"] else [p["m"][k][0], *(_int(x) for x in p["m"][k][1:])] for k in mk]
        q["sk"] = [None if k not in p["sk"] else [_int(x) for x in p["sk"][k]] for k in sk]
        while q["m"] and q["m"][-1] is None:
            q["m"].pop()
        if p.get("rs"):   # métricas de cada bloco por função também em lista, na ordem de "metrics"
            q["rs"] = [[*b[:6], [None if k not in b[6] else [b[6][k][0], *(_int(x) for x in b[6][k][1:])] for k in mk]]
                       if len(b) > 6 else b for b in p["rs"]]
            for b in q["rs"]:
                while len(b) > 6 and b[6] and b[6][-1] is None:
                    b[6].pop()
        while q["sk"] and q["sk"][-1] is None:
            q["sk"].pop()
        if p.get("photo"):
            m = PHOTO.match(p["photo"])
            if local_photos is None:
                q["ph" if m else "photo"] = int(m.group(1)) if m else p["photo"]
            elif m and m.group(1) in local_photos:  # só as fotos que a página tem na pasta ph/
                q["ph"] = int(m.group(1))
        out.append(q)
    extra = {} if local_photos is None else {"photoBase": "ph/"}
    return {**data, **extra, "packed": 1, "players": out}


def unpack(data: dict) -> dict:
    if not data.get("packed"):
        return data
    mk = [m["key"] for m in data["metrics"]]
    sk = [k["key"] for k in data["skills"]]
    players = []
    for q in data["players"]:
        p = dict(q)
        p["m"] = {k: v for k, v in zip(mk, q.get("m") or []) if v is not None}
        p["sk"] = {k: v for k, v in zip(sk, q.get("sk") or []) if v is not None}
        if q.get("rs"):
            p["rs"] = [[*b[:6], {k: v for k, v in zip(mk, b[6] or []) if v is not None}] if len(b) > 6 else b
                       for b in q["rs"]]
        if "ph" in p:
            base = data.get("photoBase")
            p["photo"] = f"{base}{p.pop('ph')}.webp" if base else f"https://media.api-sports.io/football/players/{p.pop('ph')}.png"
        players.append(p)
    return {**data, "players": players}


def write(conn: psycopg.Connection, out: Path, photos: Path | None = None) -> dict:
    from . import matches
    from .photos import available
    data = pack(build(conn), available(photos))
    games = matches.write(conn, out.parent / "m")   # jogo a jogo: um arquivo por jogador, lido sob demanda
    data["matchBase"] = "m/" if games["players"] else None
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    tmp.replace(out)  # troca atômica: a página nunca lê um arquivo pela metade
    return {"players": len(data["players"]), "competitions": len(data["competitions"]), "bytes": out.stat().st_size,
            "match_files": games["players"], "match_bytes": games["bytes"]}

"""Jogo a jogo de cada jogador para a página: um arquivo por jogador (site/m/<id>.json), lido só quando o
perfil abre.

Formato: {"v": 1, "s": [{"comp", "season", "team", "games", "gf", "ga", "xgd", "rows": [...]}]}, com
  games/gf/ga: partidas do time na temporada em que os gols por minuto puderam ser conferidos com o placar;
  xgd: saldo médio de xG do time por partida (todas as partidas com xG);
  rows: [data, adversário, mandante 0/1, terço do adversário 1-3 (1 = parte de cima da tabela), minutos,
         titular 0/1, nota, gols, assistências, gols do time com ele em campo, gols sofridos com ele em campo,
         xG a favor, xG contra, placar do time, placar do adversário, casa na escalação (só titular; o perfil
         usa para separar os jogos por função), ações com a bola ou de defesa no jogo (ACTIONS; sem estatística: null)].
Copa nacional: bloco com "cup" (nome da copa), só de quem jogou por aquele time numa liga na mesma temporada. Sem terço
do adversário: copa não tem tabela.

Gols com ele em campo: a API dá os minutos jogados, não a hora da entrada. O intervalo é estimado:
titular joga de 0 até os minutos jogados; reserva joga dos (90 − minutos) até o fim. Expulsão ou
lesão no meio confundem a estimativa, mas são raras. Gol contra: a API às vezes atribui ao time de quem
fez; o lado é conferido contra o placar final e, se não fechar de nenhum jeito, a partida fica sem
números com ele em campo.
xG com ele em campo não existe: a API dá o xG do time só pela partida inteira.
"""
from __future__ import annotations

import re
import json
import logging
from collections import defaultdict
from pathlib import Path

import psycopg

log = logging.getLogger(__name__)


# passes, finalizações, dribles tentados, desarmes, interceptações, bloqueios e defesas do goleiro: vêm da mesma fonte
# em todas as competições e temporadas. Duelos ficam de fora porque repetem dribles e desarmes.
ACTIONS = ("passes", "shots", "dribbles", "tackles", "interceptions", "blocks", "saves")


def _goal_sides(score: tuple[int, int], home: int, goals: list[tuple]) -> list[tuple[int, int]] | None:
    """[(minuto, 0 mandante / 1 visitante)], conferido com o placar. None se não fechar."""
    def sides(flip_own: bool):
        out = []
        for minute, team, own in goals:
            side = 0 if team == home else 1
            if own and flip_own:
                side = 1 - side
            out.append((minute, side))
        return out
    for flip in (False, True):
        s = sides(flip)
        if (sum(1 for _, x in s if x == 0), sum(1 for _, x in s if x == 1)) == score:
            return s
        if not any(own for _, _, own in goals):
            break
    return None


def _on_pitch(minutes: int, start: bool, length: int) -> tuple[int, int]:
    minutes = max(0, min(minutes, length))
    return (0, minutes) if start else (length - minutes, length)


def build(conn: psycopg.Connection) -> dict[int, dict]:
    team_name = dict(conn.execute("SELECT team_id, name FROM core.team"))
    cups = {c: re.sub(r"\b(D[aeo]s?)\b", lambda m: m[0].lower(), name)      # a API escreve "Copa Do Brasil"
            for c, name in conn.execute("SELECT competition_id, name FROM core.competition WHERE kind = 'Cup'")}
    tier = {}
    by_cs = defaultdict(list)
    for team, comp, season, games, points in conn.execute(
            "SELECT team_id, competition_id, season, games, points FROM mart.team_season_result WHERE games > 0"):
        if comp not in cups:
            by_cs[(comp, season)].append((points / games, team))
    for cs, teams in by_cs.items():
        teams.sort(reverse=True)
        n = len(teams)
        for i, (_, team) in enumerate(teams):
            tier[(cs, team)] = 1 + min(2, i * 3 // n)

    goals = defaultdict(list)
    for fid, minute, extra, team, own in conn.execute(
            "SELECT fixture_id, minute, extra, team_id, own_goal FROM core.fixture_goal ORDER BY fixture_id, seq"):
        goals[fid].append((min(minute or 0, 120), team, own))
    xg = defaultdict(dict)
    for fid, team, value in conn.execute("SELECT fixture_id, team_id, xg FROM core.fixture_team_stats WHERE xg IS NOT NULL"):
        xg[fid][team] = float(value)

    # nos pênaltis sem prorrogação (Copa do Brasil) o jogo tem 90 minutos; só os minutos jogados mostram isso
    extra_time = {f for (f,) in conn.execute(
        "SELECT fixture_id FROM core.player_match_stats GROUP BY 1 HAVING max(minutes) > 90")}
    fixtures = {}
    team_valid = defaultdict(lambda: [0, 0, 0])      # (comp, season, team) -> partidas conferidas, gf, ga
    team_xg = defaultdict(lambda: [0, 0.0])          # (comp, season, team) -> partidas com xG, soma do saldo
    for fid, comp, season, kickoff, home, away, hg, ag, status, loaded in conn.execute(
            """SELECT fixture_id, competition_id, season, kickoff, home_team_id, away_team_id, home_goals, away_goals,
                      status, match_stats_loaded_at IS NOT NULL
               FROM core.fixture WHERE status IN ('FT', 'AET', 'PEN') AND home_goals IS NOT NULL"""):
        sides = _goal_sides((hg, ag), home, goals.get(fid, [])) if loaded else None
        length = 120 if status == "AET" or (status == "PEN" and fid in extra_time) else 90
        fixtures[fid] = (comp, season, kickoff, home, away, hg, ag, sides, length)
        for team, gf, ga in ((home, hg, ag), (away, ag, hg)):
            if sides is not None:
                v = team_valid[(comp, season, team)]
                v[0] += 1
                v[1] += gf
                v[2] += ga
            other = away if team == home else home
            if team in xg.get(fid, {}) and other in xg[fid]:
                x = team_xg[(comp, season, team)]
                x[0] += 1
                x[1] += xg[fid][team] - xg[fid][other]

    out: dict[int, dict] = {}
    for pid, fid, team, minutes, rating, sub, g, a, slot, actions in conn.execute(
            f"""SELECT ms.player_id, ms.fixture_id, ms.team_id, ms.minutes, ms.rating, ms.substitute,
                      coalesce(ms.goals, 0), coalesce(ms.assists, 0), CASE WHEN fl.starter THEN fl.slot_role END,
                      CASE WHEN ms.passes IS NOT NULL THEN {" + ".join(f"coalesce(ms.{c}, 0)" for c in ACTIONS)} END
               FROM core.player_match_stats ms
               LEFT JOIN core.fixture_lineup fl USING (fixture_id, player_id)
               WHERE ms.minutes > 0 ORDER BY ms.player_id"""):
        f = fixtures.get(fid)
        if not f:
            continue
        comp, season, kickoff, home, away, hg, ag, sides, length = f
        is_home = team == home
        opp = away if is_home else home
        gf, ga = (hg, ag) if is_home else (ag, hg)
        on_f = on_a = None
        if sides is not None:
            lo, hi = _on_pitch(minutes, not sub, length)
            mine = 0 if is_home else 1
            on = [(m, s) for m, s in sides if lo < m <= hi or (lo == 0 and m == 0)]
            on_f, on_a = sum(1 for _, s in on if s == mine), sum(1 for _, s in on if s != mine)
        fx = xg.get(fid, {})
        row = [kickoff.date().isoformat() if kickoff else None, team_name.get(opp), int(is_home),
               tier.get(((comp, season), opp)), minutes, int(not sub),
               None if rating is None else round(float(rating), 1), g, a, on_f, on_a,
               fx.get(team), fx.get(opp), gf, ga, slot, actions]
        key = (comp, season, team)
        seasons = out.setdefault(pid, {})
        if key not in seasons:
            valid, xgs = team_valid.get(key, [0, 0, 0]), team_xg.get(key, [0, 0.0])
            seasons[key] = {"comp": comp, "season": season, "team": team_name.get(team), "games": valid[0],
                            "gf": valid[1], "ga": valid[2],
                            "xgd": round(xgs[1] / xgs[0], 3) if xgs[0] else None, "rows": [],
                            **({"cup": cups[comp]} if comp in cups else {})}
        seasons[key]["rows"].append(row)
    for pid, seasons in list(out.items()):
        league = {(season, team) for comp, season, team in seasons if comp not in cups}
        for key in [k for k in seasons if k[0] in cups and (k[1], k[2]) not in league]:
            del seasons[key]
        if not seasons:
            del out[pid]
            continue
        for s in seasons.values():
            s["rows"].sort(key=lambda r: r[0] or "")
        out[pid] = {"v": 1, "s": sorted(seasons.values(), key=lambda s: (-s["season"], s["comp"]))}
    return out


YOUTH = re.compile(r"\b(U-?\d{2}|Sub-?\d{2}|Youth|Juvenil|Jugend|Primavera|Academy|Juniors?)\b", re.I)
SAME_MOVE_DAYS = 90


def transfers(conn: psycopg.Connection) -> dict[int, list]:
    """Carreira de transferências de cada jogador (core.transfer, as duas fontes), sem base (categorias de base) e
    sem duplicatas: duas chegadas seguidas ao mesmo clube com até 90 dias de diferença são a mesma transferência
    contada pelas duas fontes; fica a que tem valor e, empatando, a da Transfermarkt.
    Linha: [data, de, para, valor pago em €, tipo, fonte, valor de mercado na chegada (último até a data)]."""
    from .value import _club_words
    from .market import name_score
    values = defaultdict(list)
    for pid, d, v in conn.execute(
            """SELECT x.internal_id, mv.value_date, mv.value_eur FROM core.market_value mv
               JOIN core.external_id x ON x.source = 'transfermarkt' AND x.entity = 'player'
                                      AND x.external_id = mv.tm_player_id::text
               ORDER BY 1, 2"""):
        values[pid].append((d, v))
    rank = lambda r: (r[3] is not None, r[5] == "transfermarkt")
    out: dict[int, list] = defaultdict(list)
    for pid, d, frm, to, fee, kind, src in conn.execute(
            """SELECT player_id, transfer_date, from_club, to_club, fee_eur, kind, source FROM core.transfer
               ORDER BY player_id, transfer_date, (fee_eur IS NULL), source DESC"""):
        if YOUTH.search(to or ""):
            continue
        rows, row = out[pid], [d, frm, to, fee, kind, src]
        last = rows[-1] if rows else None
        if last and (d - last[0]).days <= SAME_MOVE_DAYS and name_score(_club_words(to), _club_words(last[2])) >= 0.5:
            if rank(row) > rank(last):
                last[:6] = row
            continue
        rows.append(row)
    res = {}
    for pid, rows in out.items():
        for r in rows:                            # valor de mercado na chegada: o último oficial até a data
            r.append(next((vv for vd, vv in reversed(values.get(pid, [])) if vd <= r[0]), None))
        res[pid] = [[r[0].isoformat(), *r[1:]] for r in rows]
    return res


def role_views(conn: psycopg.Connection) -> dict[int, list]:
    """Score por função de cada jogo, por temporada com score combinado: blocos
    [função, minutos, jogos, score mundo, liga, país, {métrica: [valor, pct liga, pct mundo, pct país]},
     {skill: [liga, mundo, país]}]. O perfil usa para a tabela de métricas e o radar por função e combinados."""
    num = lambda v: None if v is None else round(float(v), 4)  # noqa: E731
    mets, sks = defaultdict(dict), defaultdict(dict)
    for pid, comp, season, role, metric, v, pl, pw, pc in conn.execute(
            """SELECT player_id, competition_id, season, role, metric, value, percentile, percentile_adj, percentile_country
               FROM mart.player_role_metric"""):
        mets[(pid, comp, season, role)][metric] = [num(v), num(pl), num(pw), num(pc)]
    for pid, comp, season, role, sk, own, adj, ctry in conn.execute(
            "SELECT player_id, competition_id, season, role, skill, own_level, adj_level, country_level FROM mart.player_role_skill"):
        sks[(pid, comp, season, role)][sk] = [num(own), num(adj), num(ctry)]
    out: dict[int, dict] = defaultdict(dict)
    for pid, comp, season, role, mins, matches, sa, sc, sco in conn.execute(
            """SELECT rs.player_id, rs.competition_id, rs.season, rs.role, rs.minutes, rs.matches,
                      rs.score_adj, rs.score, rs.score_country
               FROM mart.player_role_score rs
               JOIN mart.player_role_blend b USING (player_id, competition_id, season)
               ORDER BY rs.minutes DESC"""):
        k = (pid, comp, season, role)
        out[pid].setdefault((comp, season), []).append(
            [role, mins, matches, num(sa), num(sc), num(sco), mets.get(k, {}), sks.get(k, {})])
    return {pid: [{"c": c, "s": s, "b": b} for (c, s), b in v.items()] for pid, v in out.items()}


def write(conn: psycopg.Connection, folder: Path) -> dict:
    data = build(conn)
    for pid, ts in transfers(conn).items():      # transferências vão no mesmo arquivo do jogo a jogo
        data.setdefault(pid, {"v": 1, "s": []})["t"] = ts
    for pid, rv in role_views(conn).items():     # métricas e skills por função de cada jogo
        data.setdefault(pid, {"v": 1, "s": []})["r"] = rv
    folder.mkdir(parents=True, exist_ok=True)
    total = 0
    for pid, d in data.items():
        path = folder / f"{pid}.json"
        text = json.dumps(d, ensure_ascii=False, separators=(",", ":"))
        path.write_text(text, encoding="utf-8")
        total += len(text)
    log.info("jogo a jogo: %s jogadores, %.1f MB", len(data), total / 1e6)
    return {"players": len(data), "bytes": total}

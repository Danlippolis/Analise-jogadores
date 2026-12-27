"""Coleta da API e carga no banco: raw -> core. Pode rodar de novo sem duplicar (upsert)."""
from __future__ import annotations

import logging
from datetime import date

import psycopg

from . import db
from .api_football import ApiFootball, QuotaExhausted
from .transform import (FINISHED, SOURCE, fixture_rows, goal_rows, league_rows, lineup_rows, match_player_rows, merge_team_stats,
                        payload_hash, player_rows, team_rows)

log = logging.getLogger(__name__)


def load_league(conn: psycopg.Connection, body: dict, run_id: int, params: dict) -> tuple[int, list[int]]:
    """Grava a resposta de /leagues. Devolve (competition_id interno, temporadas)."""
    items = body.get("response") or []
    if not items:
        raise ValueError(f"liga não encontrada: {params}")
    with conn.transaction():
        db.save_raw(conn, source=SOURCE, endpoint="leagues", params=params, page=None,
                    payload=body, payload_hash=payload_hash(body), run_id=run_id)
        comp, seasons = league_rows(items[0])
        comp_id = db.upsert_entity(conn, SOURCE, "competition", comp)
        db.upsert_seasons(conn, comp_id, seasons)
    log.info("competição %s (%s) = id %s", comp["name"], comp["country"], comp_id)
    return comp_id, [s["season"] for s in seasons]


def load_players_page(conn: psycopg.Connection, body: dict, *, run_id: int, params: dict, page: int,
                      league_ext: int, season: int, competition_id: int, team_cache: dict[str, int]) -> int:
    """Grava uma página de /players numa transação: raw, jogadores, times e estatísticas."""
    with conn.transaction():
        raw_id = db.save_raw(conn, source=SOURCE, endpoint="players", params=params, page=page,
                             payload=body, payload_hash=payload_hash(body), run_id=run_id)
        parsed = [player_rows(item, league_ext, season) for item in body.get("response") or []]
        parsed = [(pl, tm, st) for pl, tm, st in parsed if st]
        new_teams = {t["external_id"]: t for _, tm, _ in parsed for t in tm if t["external_id"] not in team_cache}
        team_cache.update(db.upsert_entities(conn, SOURCE, "team", list(new_teams.values())))
        player_ids = db.upsert_entities(conn, SOURCE, "player", [pl for pl, _, _ in parsed])
        rows = [(player_ids[pl["external_id"]], team_cache[s["team_external_id"]], competition_id, season, SOURCE, raw_id, s)
                for pl, _, st in parsed for s in merge_team_stats(st)]
        return db.upsert_player_stats(conn, rows)


def load_teams(conn: psycopg.Connection, body: dict, run_id: int, params: dict, team_cache: dict[str, int]) -> list[str]:
    """Grava a resposta de /teams. Devolve os ids externos dos times, na ordem da API."""
    with conn.transaction():
        db.save_raw(conn, source=SOURCE, endpoint="teams", params=params, page=None,
                    payload=body, payload_hash=payload_hash(body), run_id=run_id)
        ext_ids = []
        for item in body.get("response") or []:
            t = team_rows(item)
            team_cache[t["external_id"]] = db.upsert_entity(conn, SOURCE, "team", t)
            ext_ids.append(t["external_id"])
    return ext_ids


def current_season(api: ApiFootball, league_ext: int) -> int:
    """Temporada em andamento da liga segundo a API (a marcada como current; senão a mais recente).

    Ligas europeias usam o ano de início: a Premier League 2026/27 é a temporada 2026.
    """
    items = api.get("leagues", id=league_ext).get("response") or []
    seasons = (items[0].get("seasons") or []) if items else []
    if not seasons:
        raise ValueError(f"liga {league_ext} sem temporadas na API")
    cur = [s["year"] for s in seasons if s.get("current")]
    return int(cur[0] if cur else max(s["year"] for s in seasons))


def ingest_players(conn: psycopg.Connection, api: ApiFootball, league_ext: int, season: int,
                   refresh: bool = True) -> dict:
    """Carga completa de uma liga e temporada, time por time.

    1 chamada em /leagues, 1 em /teams e as páginas de /players de cada time (~2 por time). Ir por time
    cabe no plano grátis, que só aceita até a página 3 por consulta: a liga inteira tem ~60 páginas.
    """
    params = {"league": league_ext, "season": season}
    run_id = db.start_run(conn, "api_football.players", params)
    rows = pages = 0
    teams_done: list[str] = []
    try:
        comp_id, seasons = load_league(conn, api.get("leagues", id=league_ext), run_id, {"id": league_ext})
        if season not in seasons:
            raise ValueError(f"temporada {season} não existe para a liga {league_ext} (há: {sorted(seasons)[-5:]})")
        team_cache: dict[str, int] = {}
        team_ids = load_teams(conn, api.get("teams", **params), run_id, params, team_cache)
        log.info("%s times", len(team_ids))
        for n, team_ext in enumerate(team_ids, 1):
            team_rows_before = rows
            for page, body in api.pages("players", team=team_ext, **params):
                rows += load_players_page(conn, body, run_id=run_id, params={**params, "team": team_ext, "page": page},
                                          page=page, league_ext=league_ext, season=season, competition_id=comp_id,
                                          team_cache=team_cache)
                pages += 1
            teams_done.append(team_ext)
            log.info("time %s/%s (id %s): %s linhas", n, len(team_ids), team_ext, rows - team_rows_before)
        db.finish_run(conn, run_id, "ok", api.requests_used, rows)
        if refresh:
            db.refresh_mart(conn)
        return {"run_id": run_id, "status": "ok", "teams": len(teams_done), "pages": pages, "rows": rows,
                "requests": api.requests_used}
    except QuotaExhausted as e:
        # o que já entrou fica (cada página é uma transação); rode de novo amanhã para completar
        db.finish_run(conn, run_id, "failed", api.requests_used, rows, f"cota: {e}")
        log.error("parou por cota depois de %s times: %s", len(teams_done), e)
        if refresh:
            db.refresh_mart(conn)
        return {"run_id": run_id, "status": "partial", "teams": len(teams_done), "pages": pages, "rows": rows,
                "requests": api.requests_used}
    except Exception as e:
        db.finish_run(conn, run_id, "failed", api.requests_used, rows, repr(e)[:2000])
        raise


# ---------- partidas e escalações ----------

IDS_PER_CALL = 20  # limite de /fixtures?ids=
MAX_LINEUP_ATTEMPTS = 3  # partida encerrada sem escalação na API: tenta de novo nas próximas cargas, até 3 vezes


def _competition_id(conn: psycopg.Connection, api: ApiFootball, league_ext: int, run_id: int) -> int:
    row = conn.execute("""SELECT internal_id FROM core.external_id
                          WHERE source = %s AND entity = 'competition' AND external_id = %s""",
                       (SOURCE, str(league_ext))).fetchone()
    if row:
        return row[0]
    return load_league(conn, api.get("leagues", id=league_ext), run_id, {"id": league_ext})[0]


def load_fixtures(conn: psycopg.Connection, body: dict, *, run_id: int, params: dict, competition_id: int,
                  season: int) -> dict[str, int]:
    """Grava a lista de partidas de /fixtures?league=&season=. Devolve {id externo: id interno}."""
    with conn.transaction():
        db.save_raw(conn, source=SOURCE, endpoint="fixtures", params=params, page=None,
                    payload=body, payload_hash=payload_hash(body), run_id=run_id)
        fx = [fixture_rows(it) for it in body.get("response") or [] if (it.get("fixture") or {}).get("id") is not None]
        teams = {t["external_id"]: t for f in fx for t in (f["home"], f["away"]) if t}
        team_ids = db.upsert_entities(conn, SOURCE, "team", list(teams.values()))
        rows = [{"external_id": f["external_id"], "competition_id": competition_id, "season": season,
                 "kickoff": f["kickoff"], "status": f["status"], "round": f["round"],
                 "home_goals": f["home_goals"], "away_goals": f["away_goals"],
                 "home_team_id": team_ids.get((f["home"] or {}).get("external_id")),
                 "away_team_id": team_ids.get((f["away"] or {}).get("external_id"))} for f in fx]
        return db.upsert_entities(conn, SOURCE, "fixture", rows)


def load_lineup_batch(conn: psycopg.Connection, api: ApiFootball, batch: list[tuple[int, str]], *, run_id: int) -> int:
    """Uma chamada /fixtures?ids= (até 20 partidas) e grava as escalações numa transação."""
    ids = "-".join(ext for _, ext in batch)
    body = api.get("fixtures", ids=ids)
    by_ext = {str((it.get("fixture") or {}).get("id")): it for it in body.get("response") or []}
    # se a resposta não trouxer o bloco de escalação, busca partida a partida (1 chamada cada)
    extra = {ext: api.get("fixtures/lineups", fixture=ext) for _, ext in batch
             if ext in by_ext and "lineups" not in by_ext[ext]}
    rows = 0
    with conn.transaction():
        raw_id = db.save_raw(conn, source=SOURCE, endpoint="fixtures", params={"ids": ids}, page=None,
                             payload=body, payload_hash=payload_hash(body), run_id=run_id)
        for ext, lb in extra.items():
            rid = db.save_raw(conn, source=SOURCE, endpoint="fixtures/lineups", params={"fixture": ext}, page=None,
                              payload=lb, payload_hash=payload_hash(lb), run_id=run_id)
            by_ext[ext] = {**by_ext[ext], "lineups": lb.get("response") or [], "_raw_id": rid}
        parsed, matches, goals = {}, {}, {}
        for fixture_id, ext in batch:
            item = by_ext.get(ext)
            parsed[fixture_id] = (lineup_rows(item.get("lineups")) if item else [], item.get("_raw_id", raw_id) if item else raw_id)
            matches[fixture_id] = match_player_rows(item.get("players")) if item else []
            if item and matches[fixture_id]:
                goals[fixture_id] = goal_rows(item.get("events"))
        # tudo do lote de uma vez: poucas idas ao banco por chamada da API, não por partida
        allr = [r for rs, _ in parsed.values() for r in rs] + [r for rs in matches.values() for r in rs]
        teams = {r["team"]["external_id"]: r["team"] for r in allr}
        teams.update({g["team"]["external_id"]: g["team"] for gs in goals.values() for g in gs if g["team"]})
        team_ids = db.upsert_entities(conn, SOURCE, "team", list(teams.values()))
        player_ids = db.upsert_entities(conn, SOURCE, "player", list({
            r["player_external_id"]: {"external_id": r["player_external_id"], "name": r["player_name"]} for r in allr}.values()))
        rows += db.upsert_lineups(conn, [
            {**r, "fixture_id": fid, "player_id": player_ids[r["player_external_id"]],
             "team_id": team_ids[r["team"]["external_id"]], "raw_id": rid}
            for fid, (rs, rid) in parsed.items() for r in rs])
        db.mark_lineup_attempts(conn, [(fid, bool(rs)) for fid, (rs, _) in parsed.items()])
        # jogo a jogo: estatística de cada jogador e o minuto dos gols (mesma resposta, sem chamada a mais)
        db.upsert_match_stats(conn, [
            {**r, "fixture_id": fid, "player_id": player_ids[r["player_external_id"]], "team_id": team_ids[r["team"]["external_id"]]}
            for fid, rs in matches.items() for r in rs])
        db.replace_goals(conn, {fid: [{**g, "team_id": team_ids.get(g["team"]["external_id"]) if g["team"] else None} for g in gs]
                                for fid, gs in goals.items()})
        db.mark_match_attempts(conn, [(fid, bool(rs)) for fid, rs in matches.items()])
    return rows


def ingest_lineups(conn: psycopg.Connection, api: ApiFootball, league_ext: int, season: int) -> dict:
    """Partidas da liga e escalações das encerradas que ainda não foram baixadas.

    1 chamada para a lista de partidas e 1 a cada 20 partidas novas: a temporada inteira de uma liga
    de 380 jogos custa ~20 chamadas; depois, só os jogos da rodada.
    """
    params = {"league": league_ext, "season": season}
    run_id = db.start_run(conn, "api_football.lineups", params)
    rows = done = 0
    try:
        comp_id = _competition_id(conn, api, league_ext, run_id)
        load_fixtures(conn, api.get("fixtures", **params), run_id=run_id, params=params,
                      competition_id=comp_id, season=season)
        pending = conn.execute(
            """SELECT f.fixture_id, x.external_id FROM core.fixture f
               JOIN core.external_id x ON x.source = %s AND x.entity = 'fixture' AND x.internal_id = f.fixture_id
               WHERE f.competition_id = %s AND f.season = %s AND f.status = ANY(%s)
                 AND ((f.lineups_loaded_at IS NULL AND f.lineup_attempts < %s)
                      OR (f.match_stats_loaded_at IS NULL AND f.match_stats_attempts < %s))
               ORDER BY f.kickoff, f.fixture_id""",
            (SOURCE, comp_id, season, list(FINISHED), MAX_LINEUP_ATTEMPTS, MAX_LINEUP_ATTEMPTS)).fetchall()
        log.info("%s partidas encerradas sem escalação baixada", len(pending))
        for i in range(0, len(pending), IDS_PER_CALL):
            batch = pending[i:i + IDS_PER_CALL]
            rows += load_lineup_batch(conn, api, batch, run_id=run_id)
            done += len(batch)
        db.finish_run(conn, run_id, "ok", api.requests_used, rows)
        return {"run_id": run_id, "status": "ok", "fixtures": done, "pending": len(pending), "rows": rows,
                "requests": api.requests_used}
    except QuotaExhausted as e:
        db.finish_run(conn, run_id, "failed", api.requests_used, rows, f"cota: {e}")
        log.error("escalações: parou por cota depois de %s partidas: %s", done, e)
        return {"run_id": run_id, "status": "partial", "fixtures": done, "rows": rows, "requests": api.requests_used}
    except Exception as e:
        db.finish_run(conn, run_id, "failed", api.requests_used, rows, repr(e)[:2000])
        raise


def cup_seasons(conn: psycopg.Connection, cup_ext: int, first: int, current: int) -> list[int]:
    """Temporadas da copa a buscar: a atual, sempre, e as encerradas (desde first) sem carga completa feita depois
    do último jogo delas."""
    done = {int(r[0]) for r in conn.execute(
        """SELECT DISTINCT r.params->>'season' FROM etl.load_run r
           JOIN core.external_id x ON x.source = %s AND x.entity = 'competition' AND x.external_id = r.params->>'league'
           JOIN core.season s ON s.competition_id = x.internal_id AND s.season = (r.params->>'season')::int
           WHERE r.job = 'api_football.lineups' AND r.status = 'ok' AND r.params->>'league' = %s
             AND r.finished_at::date > s.end_date""", (SOURCE, str(cup_ext)))}
    return [s for s in range(first, current) if s not in done] + [current]


def ingest_cups(conn: psycopg.Connection, api: ApiFootball, cups: list[int], first: int) -> list[dict]:
    """Copas nacionais: só partidas, escalações e estatísticas jogo a jogo (~8 chamadas por temporada). Sem
    /players: as médias, os pesos e as réguas do mart saem de core.player_season_stats e continuam só das ligas."""
    out = []
    for cup in cups:
        try:
            seasons = cup_seasons(conn, cup, first, current_season(api, cup))
        except QuotaExhausted as e:
            log.error("copa %s: parou por cota: %s", cup, e)
            return out + [{"league": cup, "step": "cup", "status": "partial"}]
        for season in reversed(seasons):      # a atual primeiro: se a cota acabar, falta a mais antiga
            res = ingest_lineups(conn, api, cup, season)
            out.append({"league": cup, "season": season, "step": "cup", **res})
            if res["status"] != "ok":
                return out
    return out


def backfill_matches(conn: psycopg.Connection, api: ApiFootball, max_calls: int | None = None) -> dict:
    """Estatísticas jogo a jogo das partidas já encerradas que ainda não as têm, em qualquer liga e temporada
    (1 chamada a cada 20 partidas). Serve para as temporadas antigas, que a carga diária não visita."""
    run_id = db.start_run(conn, "api_football.matches", {"max_calls": max_calls})
    done = calls = 0
    try:
        pending = conn.execute(
            """SELECT f.fixture_id, x.external_id FROM core.fixture f
               JOIN core.external_id x ON x.source = %s AND x.entity = 'fixture' AND x.internal_id = f.fixture_id
               WHERE f.status = ANY(%s) AND f.match_stats_loaded_at IS NULL AND f.match_stats_attempts < %s
               ORDER BY f.season DESC, f.competition_id, f.kickoff, f.fixture_id""",
            (SOURCE, list(FINISHED), MAX_LINEUP_ATTEMPTS)).fetchall()
        log.info("jogo a jogo: %s partidas encerradas sem estatística por jogador", len(pending))
        for i in range(0, len(pending), IDS_PER_CALL):
            if max_calls is not None and calls >= max_calls:
                break
            batch = pending[i:i + IDS_PER_CALL]
            load_lineup_batch(conn, api, batch, run_id=run_id)
            done += len(batch)
            calls += 1
        db.finish_run(conn, run_id, "ok", api.requests_used, done)
        return {"run_id": run_id, "status": "ok", "fixtures": done, "pending": len(pending) - done, "requests": api.requests_used}
    except QuotaExhausted as e:
        db.finish_run(conn, run_id, "failed", api.requests_used, done, f"cota: {e}")
        return {"run_id": run_id, "status": "partial", "fixtures": done, "requests": api.requests_used}


def sync_api_transfers(conn: psycopg.Connection, api: ApiFootball, every_days: int = 7, max_calls: int = 200) -> dict:
    """/transfers da API-Football para os times da temporada mais recente de cada competição (uma chamada por
    time). Complementa a base aberta da Transfermarkt nas janelas depois de 07/2026. Refeito a cada
    every_days dias; só grava chegadas de jogadores e times que já temos."""
    from .market import parse_api_fee
    row = conn.execute("SELECT value FROM etl.setting WHERE key = 'transfers_fetched_at'").fetchone()
    if row and row[0]:
        last = date.fromisoformat(row[0][:10])
        if (date.today() - last).days < every_days:
            return {"skipped": True, "last": str(last)}
    teams = conn.execute(
        """WITH cur AS (SELECT competition_id, max(season) AS season FROM core.fixture
                        JOIN core.competition c USING (competition_id)
                        WHERE c.kind IS DISTINCT FROM 'Cup' GROUP BY 1)
           SELECT DISTINCT x.external_id, x.internal_id
           FROM core.fixture f JOIN cur USING (competition_id, season)
           JOIN core.external_id x ON x.source = %s AND x.entity = 'team' AND x.internal_id IN (f.home_team_id, f.away_team_id)
           ORDER BY 1""", (SOURCE,)).fetchall()
    players = dict(conn.execute("SELECT external_id, internal_id FROM core.external_id WHERE source = %s AND entity = 'player'",
                                (SOURCE,)).fetchall())
    team_ids = dict(conn.execute("SELECT external_id, internal_id FROM core.external_id WHERE source = %s AND entity = 'team'",
                                 (SOURCE,)).fetchall())
    rows, calls = [], 0
    for ext, _ in teams:
        if calls >= max_calls:
            break
        try:
            data = api.get("transfers", team=ext)
        except Exception as e:  # noqa: BLE001 - quota ou erro pontual: segue sem
            log.warning("transferências da API: parou em %s (%s)", ext, e)
            break
        calls += 1
        for item in data.get("response", []):
            pid = players.get(str((item.get("player") or {}).get("id")))
            if pid is None:
                continue
            for tr in item.get("transfers", []):
                tin = (tr.get("teams") or {}).get("in") or {}
                tout = (tr.get("teams") or {}).get("out") or {}
                if str(tin.get("id")) != str(ext) or not tr.get("date") or tr["date"] < "2010-01-01":
                    continue
                kind, fee = parse_api_fee(tr.get("type"))
                rows.append((pid, tr["date"][:10], tout.get("name"), tin.get("name") or "?", team_ids.get(str(tin.get("id"))), fee, kind))
    with conn.transaction():
        with conn.cursor() as cur:
            cur.executemany("""INSERT INTO core.transfer (source, player_id, transfer_date, from_club, to_club, to_team_id, fee_eur, kind)
                               VALUES ('api_football', %s, %s, %s, %s, %s, %s, %s)
                               ON CONFLICT (source, player_id, transfer_date, to_club)
                               DO UPDATE SET fee_eur = EXCLUDED.fee_eur, kind = EXCLUDED.kind, to_team_id = EXCLUDED.to_team_id""", rows)
        if calls == len(teams):
            conn.execute("UPDATE etl.setting SET value = %s WHERE key = 'transfers_fetched_at'", (date.today().isoformat(),))
    log.info("transferências da API: %s times, %s chegadas", calls, len(rows))
    return {"skipped": False, "teams": calls, "arrivals": len(rows)}

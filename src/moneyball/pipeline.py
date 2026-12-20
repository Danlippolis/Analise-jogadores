"""Coleta da API e carga no banco: raw -> core. Pode rodar de novo sem duplicar (upsert)."""
from __future__ import annotations

import logging

import psycopg

from . import db
from .api_football import ApiFootball, QuotaExhausted
from .transform import SOURCE, league_rows, merge_team_stats, payload_hash, player_rows, team_rows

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


def ingest_players(conn: psycopg.Connection, api: ApiFootball, league_ext: int, season: int) -> dict:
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
        db.refresh_mart(conn)
        return {"run_id": run_id, "status": "ok", "teams": len(teams_done), "pages": pages, "rows": rows,
                "requests": api.requests_used}
    except QuotaExhausted as e:
        # o que já entrou fica (cada página é uma transação); rode de novo amanhã para completar
        db.finish_run(conn, run_id, "failed", api.requests_used, rows, f"cota: {e}")
        log.error("parou por cota depois de %s times: %s", len(teams_done), e)
        db.refresh_mart(conn)
        return {"run_id": run_id, "status": "partial", "teams": len(teams_done), "pages": pages, "rows": rows,
                "requests": api.requests_used}
    except Exception as e:
        db.finish_run(conn, run_id, "failed", api.requests_used, rows, repr(e)[:2000])
        raise

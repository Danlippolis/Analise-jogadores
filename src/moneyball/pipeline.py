"""Coleta da API e carga no banco: raw -> core. Pode rodar de novo sem duplicar (upsert)."""
from __future__ import annotations

import logging

import psycopg

from . import db
from .api_football import ApiFootball, QuotaExhausted
from .transform import SOURCE, league_rows, merge_team_stats, payload_hash, player_rows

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
        rows = []
        for item in body.get("response") or []:
            player, teams, stats = player_rows(item, league_ext, season)
            if not stats:
                continue
            player_id = db.upsert_entity(conn, SOURCE, "player", player)
            for t in teams:
                if t["external_id"] not in team_cache:
                    team_cache[t["external_id"]] = db.upsert_entity(conn, SOURCE, "team", t)
            for s in merge_team_stats(stats):
                rows.append((player_id, team_cache[s["team_external_id"]], competition_id, season, SOURCE, raw_id, s))
        return db.upsert_player_stats(conn, rows)


def ingest_players(conn: psycopg.Connection, api: ApiFootball, league_ext: int, season: int) -> dict:
    """Carga completa de uma liga e temporada: 1 chamada em /leagues + todas as páginas de /players."""
    params = {"league": league_ext, "season": season}
    run_id = db.start_run(conn, "api_football.players", params)
    rows = pages = 0
    try:
        comp_id, seasons = load_league(conn, api.get("leagues", id=league_ext), run_id, {"id": league_ext})
        if season not in seasons:
            raise ValueError(f"temporada {season} não existe para a liga {league_ext} (há: {sorted(seasons)[-5:]})")
        team_cache: dict[str, int] = {}
        for page, body in api.pages("players", **params):
            n = load_players_page(conn, body, run_id=run_id, params={**params, "page": page}, page=page,
                                  league_ext=league_ext, season=season, competition_id=comp_id, team_cache=team_cache)
            rows += n
            pages = page
            total = (body.get("paging") or {}).get("total")
            log.info("página %s/%s: %s linhas", page, total, n)
        db.finish_run(conn, run_id, "ok", api.requests_used, rows)
        return {"run_id": run_id, "status": "ok", "pages": pages, "rows": rows, "requests": api.requests_used}
    except QuotaExhausted as e:
        # o que já entrou fica (cada página é uma transação); rode de novo amanhã para completar
        db.finish_run(conn, run_id, "failed", api.requests_used, rows, f"cota: {e}")
        log.error("parou por cota depois de %s páginas: %s", pages, e)
        return {"run_id": run_id, "status": "partial", "pages": pages, "rows": rows, "requests": api.requests_used}
    except Exception as e:
        db.finish_run(conn, run_id, "failed", api.requests_used, rows, repr(e)[:2000])
        raise

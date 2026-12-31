"""Linha de comando.

  python -m moneyball migrate
  python -m moneyball ingest --league 71 --season 2026   # jogadores, escalações, funções e mart
  python -m moneyball roles --season 2026                 # recalcula as funções (volante, ponta...) e o mart
  python -m moneyball report --league 71 --season 2026 --group MID --metric recoveries90
  python -m moneyball export            # gera site/data.json a partir do mart
  python -m moneyball serve             # exporta e abre a página em http://localhost:8000
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from datetime import date

from dotenv import load_dotenv

from pathlib import Path

from . import db, export
from .api_football import ApiFootball
from . import roles
from .pipeline import backfill_matches, current_season, ingest_cups, ingest_lineups, ingest_players, sync_api_transfers


def _env(name: str) -> str:
    v = os.environ.get(name)
    if not v:
        sys.exit(f"falta a variável de ambiente {name} (veja .env.example)")
    return v


def _seasons(text: str) -> list[int]:
    """'2024' / '2022,2023' / '2022-2025' -> lista de anos."""
    out: list[int] = []
    for part in str(text).replace(" ", "").split(","):
        if "-" in part:
            lo, hi = (int(x) for x in part.split("-"))
            out.extend(range(lo, hi + 1))
        elif part:
            out.append(int(part))
    return out


def _market(conn, force: bool = False) -> None:
    """Valor de mercado e câmbio; uma falha aqui não derruba a carga (fica o que já estava no banco)."""
    from .market import sync_fx, sync_market
    try:
        print(json.dumps({"step": "market", **sync_market(conn, force=force)}, default=str))
    except Exception as e:  # noqa: BLE001 - fonte externa opcional
        logging.getLogger(__name__).warning("valor de mercado: não atualizou (%s)", e)
    try:
        print(json.dumps({"step": "fx", **sync_fx(conn)}, default=str))
    except Exception as e:  # noqa: BLE001
        logging.getLogger(__name__).warning("câmbio: não atualizou (%s)", e)


def pending_seasons(conn, leagues: str, first: int, last: int) -> list[int]:
    """Temporadas entre first e last em que alguma liga ainda não teve jogadores e partidas carregados com
    sucesso: numa base nova (ou recriada do zero pela API) são as que a carga ainda precisa buscar."""
    done = {(int(r[0]), int(r[1])) for r in conn.execute(
        """SELECT params->>'league', params->>'season' FROM etl.load_run
           WHERE job IN ('api_football.players', 'api_football.lineups') AND status = 'ok'
           GROUP BY 1, 2 HAVING count(DISTINCT job) = 2""")}
    lgs = [int(x) for x in str(leagues).replace(" ", "").split(",") if x]
    return sorted({s for lg in lgs for s in range(first, last + 1) if (lg, s) not in done})


def _ids(text: str) -> list[int]:
    return [int(x) for x in str(text).replace(" ", "").split(",") if x]


def main(argv: list[str] | None = None) -> None:
    load_dotenv()
    ap = argparse.ArgumentParser(prog="moneyball")
    ap.add_argument("-v", "--verbose", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("migrate", help="aplica as migrations pendentes")

    ing = sub.add_parser("ingest", help="baixa jogadores e estatísticas de uma liga/temporada")
    ing.add_argument("--league", default=os.environ.get("LEAGUE_ID", "71"),
                     help="id(s) da liga na API-Football, separados por vírgula (71 = Série A, 72 = Série B)")
    ing.add_argument("--season", default=os.environ.get("SEASON") or "current",
                     help="temporada(s), separadas por vírgula (ex.: 2022,2023,2024); 'current' = a temporada em "
                          "andamento de cada liga, pela API (Brasileirão 2026 e Premier League 2026/27 = 2026)")
    ing.add_argument("--cup", default=os.environ.get("CUP_ID", ""),
                     help="id(s) das copas nacionais (73 = Copa do Brasil): só jogo a jogo, desde --cup-from; entram no nível, "
                          "não no ranking nem nas réguas")
    ing.add_argument("--cup-from", type=int, default=int(os.environ.get("HISTORY_FROM", 2022)))
    ing.add_argument("--max-requests", type=int, default=int(os.environ.get("MAX_REQUESTS", 90)))
    ing.add_argument("--interval", type=float, default=float(os.environ.get("REQUEST_INTERVAL", 6.5)), help="segundos entre chamadas")
    ing.add_argument("--no-lineups", action="store_true", help="não baixa as escalações (funções ficam como estão)")
    ing.add_argument("--match-calls", type=int, default=int(os.environ.get("MATCH_CALLS", 600)),
                     help="chamadas para completar o jogo a jogo de temporadas antigas (20 partidas cada)")

    mat = sub.add_parser("matches", help="baixa o jogo a jogo das partidas encerradas que ainda não o têm")
    mat.add_argument("--max-calls", type=int, default=600)
    mat.add_argument("--max-requests", type=int, default=int(os.environ.get("MAX_REQUESTS", 1500)))
    mat.add_argument("--interval", type=float, default=float(os.environ.get("REQUEST_INTERVAL", 0.5)))

    rol = sub.add_parser("roles", help="recalcula a função de cada jogador (escalação + estatística) e o mart")
    rol.add_argument("--season", default=os.environ.get("SEASON") or str(date.today().year),
                     help="temporada(s), separadas por vírgula; 'all' = todas as que estão no banco")

    rep = sub.add_parser("report", help="top 15 de uma métrica, para conferir a carga")
    rep.add_argument("--league", type=int, default=71)
    rep.add_argument("--season", type=int, default=date.today().year)
    rep.add_argument("--group", default="MID")
    rep.add_argument("--metric", default="rating")

    pen = sub.add_parser("pending-seasons", help="temporadas encerradas ainda não carregadas por completo (base nova)")
    pen.add_argument("--league", default=os.environ.get("LEAGUE_ID", "71"))
    pen.add_argument("--from-season", type=int, default=int(os.environ.get("HISTORY_FROM", 2022)))

    pit = sub.add_parser("pitch", help="métricas avançadas da PitchAPI (passes progressivos, xA, xT...); precisa de PITCHAPI_KEY")
    pit.add_argument("--max-requests", type=int, default=int(os.environ.get("PITCHAPI_MAX_REQUESTS", 5000)))
    pit.add_argument("--refresh", action="store_true", help="recalcula o mart no fim (a carga diária já recalcula depois)")

    sub.add_parser("refresh", help="recalcula o mart (depois de mudar pesos, nível de liga ou perfis à mão)")

    mkt = sub.add_parser("market", help="valor de mercado (base aberta da Transfermarkt), câmbio do euro e o mart")
    mkt.add_argument("--force", action="store_true", help="baixa a base mesmo sem mudança de versão")

    cop = sub.add_parser("cup", help="só as copas nacionais: temporadas que faltam e a atual, e recalcula o mart")
    cop.add_argument("--cup", default=os.environ.get("CUP_ID") or "73")
    cop.add_argument("--cup-from", type=int, default=int(os.environ.get("HISTORY_FROM", 2022)))
    cop.add_argument("--max-requests", type=int, default=int(os.environ.get("MAX_REQUESTS", 90)))
    cop.add_argument("--interval", type=float, default=float(os.environ.get("REQUEST_INTERVAL", 6.5)))
    sub.add_parser("big-games", help="avalia se jogos grandes mereceriam peso maior no score (não muda nada)")
    sub.add_parser("regua", help="diagnóstico da régua mundo; não altera γ nem outros parâmetros")

    exp = sub.add_parser("export", help="gera o JSON da página a partir do mart")
    exp.add_argument("--out", type=Path, default=Path("site/data.json"))
    exp.add_argument("--photos", type=Path, default=None,
                     help="pasta com as fotos já baixadas (site/ph): a página usa só essas, servidas por ela mesma")

    pho = sub.add_parser("photos", help="baixa as fotos que faltam para a pasta da página (site/ph)")
    pho.add_argument("--dir", type=Path, default=Path("site/ph"))
    pho.add_argument("--limit", type=int, default=3000, help="máximo de fotos baixadas nesta rodada")

    srv = sub.add_parser("serve", help="exporta e serve a página localmente")
    srv.add_argument("--port", type=int, default=8000)

    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)

    with db.connect(_env("DATABASE_URL")) as conn:
        if a.cmd == "migrate":
            done = db.migrate(conn)
            print("nada a aplicar" if not done else "aplicadas: " + ", ".join(done))
        elif a.cmd == "ingest":
            db.migrate(conn)
            leagues = _ids(a.league)
            results = []
            cup_results: list[dict] = []
            done_seasons: list[int] = []
            plan: list[tuple[int, int]] = []
            try:
                with ApiFootball(_env("APIFOOTBALL_KEY"), min_interval=a.interval, max_requests=a.max_requests) as api:
                    if a.season == "current":
                        plan = sorted((current_season(api, lg), lg) for lg in leagues)
                    else:
                        plan = [(season, lg) for season in _seasons(a.season) for lg in leagues]
                    print(json.dumps({"plano": [{"temporada": s_, "liga": l_} for s_, l_ in plan]}))
                    for season, lg in plan:
                        if season not in done_seasons:
                            done_seasons.append(season)
                        res = ingest_players(conn, api, lg, season, refresh=False)
                        results.append({"league": lg, "season": season, "step": "players", **res})
                        print(json.dumps(results[-1]))
                        if res["status"] == "partial":  # cota acabou: o resto fica para a próxima execução
                            break
                        if not a.no_lineups:
                            res = ingest_lineups(conn, api, lg, season)
                            results.append({"league": lg, "season": season, "step": "lineups", **res})
                            print(json.dumps(results[-1]))
                            if res["status"] == "partial":
                                break
                    cups = _ids(a.cup)
                    if cups and not a.no_lineups and all(r["status"] == "ok" for r in results):
                        for res in ingest_cups(conn, api, cups, a.cup_from):
                            cup_results.append(res)
                            print(json.dumps(res))
                    # jogo a jogo das temporadas antigas (a carga diária só visita a atual); para quando acabar
                    if not a.no_lineups and a.match_calls > 0 and all(r["status"] == "ok" for r in results):
                        print(json.dumps({"step": "matches", **backfill_matches(conn, api, max_calls=a.match_calls)}))
                    # transferências recentes (a base aberta da Transfermarkt para em 07/2026); a cada 7 dias
                    if all(r["status"] == "ok" for r in results):
                        print(json.dumps({"step": "transfers", **sync_api_transfers(conn, api)}))
            finally:  # mesmo com erro: o que entrou ganha função e aparece no mart
                for season in done_seasons:
                    print(json.dumps(roles.classify(conn, season)))
                _market(conn)
                db.refresh_mart(conn)
            expected = len(plan) * (1 if a.no_lineups else 2)
            if any(r["status"] != "ok" for r in results + cup_results) or len(results) < expected:
                sys.exit(2)
        elif a.cmd == "pending-seasons":
            db.migrate(conn)
            print(",".join(str(s_) for s_ in pending_seasons(conn, a.league, a.from_season, date.today().year - 1)))
        elif a.cmd == "market":
            db.migrate(conn)
            _market(conn, force=a.force)
            db.refresh_mart(conn)
        elif a.cmd == "matches":
            db.migrate(conn)
            with ApiFootball(_env("APIFOOTBALL_KEY"), min_interval=a.interval, max_requests=a.max_requests) as api:
                print(json.dumps(backfill_matches(conn, api, max_calls=a.max_calls)))
            db.refresh_mart(conn)
        elif a.cmd == "roles":
            db.migrate(conn)
            seasons = ([r[0] for r in conn.execute("SELECT DISTINCT season FROM core.player_season_stats ORDER BY 1")]
                       if a.season == "all" else _seasons(a.season))
            for season in seasons:
                print(json.dumps(roles.classify(conn, season)))
            print(f"mart recalculado em {db.refresh_mart(conn):.1f} s")
        elif a.cmd == "pitch":
            key = os.environ.get("PITCHAPI_KEY", "").strip()
            if not key:
                print(json.dumps({"pitchapi": "sem PITCHAPI_KEY: nada a fazer"}))
            else:
                from .pitchapi import PitchApi, sync as pitch_sync
                db.migrate(conn)
                with PitchApi(key, max_requests=a.max_requests) as api:
                    print(json.dumps(pitch_sync(conn, api), ensure_ascii=False, default=float))
                if a.refresh:
                    print(f"mart recalculado em {db.refresh_mart(conn):.1f} s")
        elif a.cmd == "cup":
            db.migrate(conn)
            with ApiFootball(_env("APIFOOTBALL_KEY"), min_interval=a.interval, max_requests=a.max_requests) as api:
                res = ingest_cups(conn, api, _ids(a.cup), a.cup_from)
                print(json.dumps({"chamadas": api.requests_used, "temporadas": res}))
            print(f"mart recalculado em {db.refresh_mart(conn):.1f} s")
            if any(r["status"] != "ok" for r in res):
                sys.exit(2)
        elif a.cmd == "big-games":
            from .biggames import evaluate
            print(json.dumps(evaluate(conn), ensure_ascii=False, indent=1))
        elif a.cmd == "regua":
            from .regua import report as world_ruler
            db.migrate(conn)
            print(json.dumps(world_ruler(conn), ensure_ascii=False, indent=1))
        elif a.cmd == "refresh":
            db.migrate(conn)
            print(f"mart recalculado em {db.refresh_mart(conn):.1f} s")
        elif a.cmd in ("export", "serve"):
            db.migrate(conn)
            out = a.out if a.cmd == "export" else Path("site/data.json")
            print(json.dumps(export.write(conn, out, photos=getattr(a, "photos", None))))
        elif a.cmd == "photos":
            from . import photos
            print(json.dumps(photos.sync(conn, a.dir, limit=a.limit)))
        elif a.cmd == "report":
            rows = conn.execute(
                """SELECT p.name, t.name, pp.minutes, round(pp.value::numeric, 2), pp.percentile
                   FROM mart.player_percentile pp
                   JOIN core.external_id x ON x.source = 'api_football' AND x.entity = 'competition'
                                          AND x.external_id = %s AND x.internal_id = pp.competition_id
                   JOIN core.player p USING (player_id)
                   JOIN mart.player_season ps USING (player_id, competition_id, season)
                   JOIN core.team t ON t.team_id = ps.main_team_id
                   WHERE pp.season = %s AND pp.position_group = %s AND pp.metric = %s AND pp.eligible
                   ORDER BY pp.percentile DESC, pp.value DESC LIMIT 15""",
                (str(a.league), a.season, a.group, a.metric)).fetchall()
            for r in rows:
                print(f"{r[0]:<28} {r[1]:<22} {r[2]:>5} min  {r[3]:>7}  p{r[4]}")
            if not rows:
                print("sem linhas: confira liga, temporada, grupo (GK/DEF/MID/ATT) e métrica (mart.metric_def)")
    # fora do "with": a conexão fecha antes, para o Neon poder suspender o compute enquanto a página roda
    if a.cmd == "serve":
        _serve(Path("site"), a.port)


def _serve(folder: Path, port: int) -> None:
    import functools
    import http.server

    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(folder))
    with http.server.ThreadingHTTPServer(("127.0.0.1", port), handler) as httpd:
        print(f"abra http://localhost:{port}  (Ctrl+C para parar)")
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass

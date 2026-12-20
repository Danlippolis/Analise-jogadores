"""Testes de ponta a ponta num Postgres de verdade. Rodam só com TEST_DATABASE_URL definido.
ATENÇÃO: apagam os schemas raw/core/etl/mart desse banco. Nunca aponte para o banco de produção."""
import os

import pytest

from moneyball import db
from moneyball.pipeline import ingest_players

from fake_api import FakeApi, LEAGUE, SEASON, players_pages

URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="defina TEST_DATABASE_URL para rodar")


@pytest.fixture()
def conn():
    with db.connect(URL) as c:
        with c.transaction():
            c.execute("DROP SCHEMA IF EXISTS mart, etl, core, raw CASCADE; DROP TABLE IF EXISTS public.schema_migration")
        db.migrate(c)
        yield c


def count(conn, sql, *args):
    return conn.execute(sql, args).fetchone()[0]


def test_migrate_is_idempotent(conn):
    assert db.migrate(conn) == []


def test_ingest_loads_everything(conn):
    res = ingest_players(conn, FakeApi(), LEAGUE, SEASON)
    assert res["status"] == "ok" and res["pages"] == 3
    assert count(conn, "SELECT count(*) FROM core.player") == 45
    assert count(conn, "SELECT count(*) FROM core.team") == 3
    assert count(conn, "SELECT count(*) FROM core.player_season_stats") == 46  # um jogador em 2 times
    assert count(conn, "SELECT count(*) FROM raw.api_response") == 4           # 1 liga + 3 páginas
    assert count(conn, "SELECT count(*) FROM mart.player_season") == 45
    assert count(conn, "SELECT status FROM etl.load_run") == "ok"


def test_rerun_does_not_duplicate(conn):
    ingest_players(conn, FakeApi(), LEAGUE, SEASON)
    ingest_players(conn, FakeApi(), LEAGUE, SEASON)
    assert count(conn, "SELECT count(*) FROM core.player") == 45
    assert count(conn, "SELECT count(*) FROM core.player_season_stats") == 46
    assert count(conn, "SELECT count(*) FROM raw.api_response") == 4  # mesmas respostas, mesmo hash


def test_update_overwrites_stats(conn):
    ingest_players(conn, FakeApi(), LEAGUE, SEASON)
    pages = players_pages()
    pages[0]["response"][0]["statistics"][0]["games"]["minutes"] = 1234
    ingest_players(conn, FakeApi(pages), LEAGUE, SEASON)
    mins = count(conn, """SELECT s.minutes FROM core.player_season_stats s
                          JOIN core.external_id x ON x.entity = 'player' AND x.internal_id = s.player_id
                          WHERE x.external_id = '50000'""")
    assert mins == 1234


def test_percentiles(conn):
    ingest_players(conn, FakeApi(), LEAGUE, SEASON)
    rows = conn.execute("""SELECT percentile, eligible, minutes FROM mart.player_percentile
                           WHERE metric = 'recoveries90'""").fetchall()
    assert rows
    for pct, eligible, minutes in rows:
        assert (pct is not None) == eligible
        assert eligible == (minutes >= 450)
        assert pct is None or 0 <= pct <= 100
    # métrica "menos é melhor": quem faz menos falta fica com o maior percentil
    best = conn.execute("""SELECT value FROM mart.player_percentile WHERE metric = 'fouls_committed90' AND eligible
                           AND position_group = 'MID' ORDER BY percentile DESC LIMIT 1""").fetchone()[0]
    low = conn.execute("""SELECT min(value) FROM mart.player_percentile WHERE metric = 'fouls_committed90' AND eligible
                          AND position_group = 'MID'""").fetchone()[0]
    assert best == low


def test_manual_profile_overrides_group(conn):
    ingest_players(conn, FakeApi(), LEAGUE, SEASON)
    pid = count(conn, "SELECT internal_id FROM core.external_id WHERE entity = 'player' AND external_id = '50003'")
    with conn.transaction():
        conn.execute("INSERT INTO core.player_role (player_id, season, profile) VALUES (%s, %s, 'dm')", (pid, SEASON))
    assert count(conn, "SELECT position_group FROM mart.player_group WHERE player_id = %s", pid) == "dm"


def test_failed_page_rolls_back_only_that_page(conn):
    pages = players_pages()
    pages[1]["response"][0]["statistics"][0]["games"]["minutes"] = -5  # viola a CHECK
    with pytest.raises(Exception):
        ingest_players(conn, FakeApi(pages), LEAGUE, SEASON)
    assert count(conn, "SELECT count(*) FROM core.player") == 20       # só a página 1 entrou
    assert count(conn, "SELECT status FROM etl.load_run") == "failed"


def test_score_and_export(conn, tmp_path):
    from moneyball import export
    ingest_players(conn, FakeApi(), LEAGUE, SEASON)
    rows = conn.execute("SELECT score, coverage FROM mart.player_score").fetchall()
    assert rows and all(s is None or 0 <= s <= 100 for s, _ in rows)
    # todo perfil só usa métricas que existem no catálogo (FK) e todo grupo da API tem pesos
    groups = {g for (g,) in conn.execute("SELECT DISTINCT position_group FROM mart.player_group")}
    weighted = {p for (p,) in conn.execute("SELECT DISTINCT profile FROM mart.profile_weight")}
    assert groups <= weighted
    info = export.write(conn, tmp_path / "data.json")
    assert info["players"] == 45 and info["competitions"] == 1
    import json
    data = json.loads((tmp_path / "data.json").read_text())
    p = next(x for x in data["players"] if x["score"] is not None)
    assert set(p["m"]) and all(len(v) == 2 for v in p["m"].values())
    assert data["lastLoad"]["status"] == "ok"

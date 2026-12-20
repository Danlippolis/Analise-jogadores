"""Testes de ponta a ponta num Postgres de verdade. Rodam só com TEST_DATABASE_URL definido.
ATENÇÃO: apagam os schemas raw/core/etl/mart desse banco. Nunca aponte para o banco de produção."""
import os

import pytest

from moneyball import db
from moneyball.pipeline import ingest_players

from fake_api import FakeApi, LEAGUE, SEASON, players_items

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
    assert res["status"] == "ok" and res["teams"] == 3 and res["pages"] == 3
    assert count(conn, "SELECT count(*) FROM core.player") == 45
    assert count(conn, "SELECT count(*) FROM core.team") == 3
    assert count(conn, "SELECT count(*) FROM core.player_season_stats") == 46  # um jogador em 2 times
    assert count(conn, "SELECT count(*) FROM raw.api_response") == 5           # liga + times + 1 página por time
    assert count(conn, "SELECT count(*) FROM core.team WHERE country = 'Brazil'") == 3
    assert count(conn, "SELECT count(*) FROM mart.player_season") == 45
    assert count(conn, "SELECT status FROM etl.load_run") == "ok"


def test_rerun_does_not_duplicate(conn):
    ingest_players(conn, FakeApi(), LEAGUE, SEASON)
    ingest_players(conn, FakeApi(), LEAGUE, SEASON)
    assert count(conn, "SELECT count(*) FROM core.player") == 45
    assert count(conn, "SELECT count(*) FROM core.player_season_stats") == 46
    assert count(conn, "SELECT count(*) FROM raw.api_response") == 5  # mesmas respostas, mesmo hash


def test_update_overwrites_stats(conn):
    ingest_players(conn, FakeApi(), LEAGUE, SEASON)
    items = players_items()
    items[0]["statistics"][0]["games"]["minutes"] = 1234
    ingest_players(conn, FakeApi(items), LEAGUE, SEASON)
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
    db.refresh_mart(conn)
    assert count(conn, "SELECT position_group FROM mart.player_group WHERE player_id = %s", pid) == "dm"


def test_failed_page_rolls_back_only_that_page(conn):
    items = players_items()
    items[1]["statistics"][0]["games"]["minutes"] = -5  # jogador do 2º time: viola a CHECK
    with pytest.raises(Exception):
        ingest_players(conn, FakeApi(items), LEAGUE, SEASON)
    assert count(conn, "SELECT count(*) FROM core.player") == 15       # só o 1º time entrou
    assert count(conn, "SELECT status FROM etl.load_run") == "failed"


def test_free_plan_page_cap_by_team(conn):
    # 120 jogadores em 3 times (~40 por time, 2 páginas cada); o plano grátis aceita até a página 3
    items = players_items(n_players=120)
    res = ingest_players(conn, FakeApi(items, page_cap=3), LEAGUE, SEASON)
    assert res["status"] == "ok"
    assert count(conn, "SELECT count(*) FROM core.player") == 120


def test_page_cap_cuts_big_team_without_failing(conn):
    items = players_items(n_players=45)
    res = ingest_players(conn, FakeApi(items, per_page=5, page_cap=2), LEAGUE, SEASON)  # 10 por time, no máximo
    assert res["status"] == "ok"
    assert count(conn, "SELECT count(*) FROM core.player") < 45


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
    assert set(p["m"]) and all(len(v) == 3 for v in p["m"].values())
    assert data["lastLoad"]["status"] == "ok"


def test_team_coverage(conn):
    ingest_players(conn, FakeApi(), LEAGUE, SEASON)
    rows = conn.execute("SELECT team, players, pct_of_median FROM mart.team_coverage ORDER BY team").fetchall()
    assert len(rows) == 3 and all(r[2] > 0 for r in rows)


TEAMS_B = [(2001, "Time D"), (2002, "Time E"), (2003, "Time F")]


def test_two_leagues_skills_adjusted_by_level(conn, tmp_path):
    from moneyball import export
    ingest_players(conn, FakeApi(league=71), 71, SEASON)
    # Série B com exatamente os mesmos números da A, em outros jogadores e times
    items_b = players_items(league=72, id_offset=1000, teams=TEAMS_B)
    ingest_players(conn, FakeApi(items_b, league=72, teams=TEAMS_B), 72, SEASON)
    lv = dict(conn.execute("SELECT name, strength FROM mart.competition_level").fetchall())
    assert {k: float(v) for k, v in lv.items()} == {"Serie A": 1.0, "Serie B": 0.85}
    # mesmo valor bruto: o jogador da B fica com percentil ajustado menor (métrica "mais é melhor")
    a, b = conn.execute("""
        SELECT max(pa.percentile_adj) FILTER (WHERE x.external_id = '50000'),
               max(pa.percentile_adj) FILTER (WHERE x.external_id = '51000')
        FROM mart.player_metric_adj pa
        JOIN core.external_id x ON x.entity = 'player' AND x.internal_id = pa.player_id
        WHERE pa.metric = 'saves90'""").fetchone()
    assert a is not None and b is not None and a > b
    # na própria liga os dois têm o mesmo percentil
    own = conn.execute("""SELECT array_agg(DISTINCT pp.percentile) FROM mart.player_percentile pp
                          JOIN core.external_id x ON x.entity = 'player' AND x.internal_id = pp.player_id
                          WHERE pp.metric = 'saves90' AND x.external_id IN ('50000', '51000')""").fetchone()[0]
    assert len(own) == 1
    skills = conn.execute("SELECT count(*), count(*) FILTER (WHERE adj_level BETWEEN 0 AND 100) FROM mart.player_skill").fetchone()
    assert skills[0] > 0 and skills[0] == skills[1]
    info = export.write(conn, tmp_path / "data.json")
    import json
    data = json.loads((tmp_path / "data.json").read_text())
    assert {c["ext"] for c in data["competitions"]} == {"71", "72"}
    assert {s["key"] for s in data["skills"]} >= {"finalizacao", "defesa", "gk_defesas"}
    p = next(x for x in data["players"] if x["sk"])
    assert all(len(v) == 2 for v in p["sk"].values()) and all(len(v) == 3 for v in p["m"].values())
    assert info["competitions"] == 2


def test_mart_is_materialized_and_fast(conn):
    import time
    TA = [(1000 + i, f"A{i}") for i in range(20)]
    ingest_players(conn, FakeApi(players_items(n_players=1100, league=71, teams=TA), league=71, teams=TA), 71, SEASON)
    kinds = dict(conn.execute("""SELECT c.relname, c.relkind FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                                 WHERE n.nspname = 'mart' AND c.relname IN ('player_season', 'player_skill', 'player_card')""").fetchall())
    assert kinds == {"player_season": "m", "player_skill": "m", "player_card": "v"}
    t = time.monotonic()
    conn.execute("SELECT count(*) FROM mart.player_card").fetchone()
    conn.execute("SELECT count(*) FROM mart.player_skill").fetchone()
    assert time.monotonic() - t < 2

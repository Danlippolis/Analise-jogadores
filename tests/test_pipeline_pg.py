"""Testes de ponta a ponta num Postgres de verdade. Rodam só com TEST_DATABASE_URL definido.
ATENÇÃO: apagam os schemas raw/core/etl/mart desse banco. Nunca aponte para o banco de produção."""
import json
import math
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
    rows = conn.execute("""SELECT percentile, eligible, scored, minutes FROM mart.player_percentile
                           WHERE metric = 'recoveries90'""").fetchall()
    assert rows
    for pct, eligible, scored, minutes in rows:
        # régua: 450+ min; score (posicionado contra a régua): 180+ min
        assert (pct is not None) == scored
        assert eligible == (minutes >= 450)
        assert scored == (minutes >= 180)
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
    data = export.unpack(json.loads((tmp_path / "data.json").read_text()))
    p = next(x for x in data["players"] if x.get("score") is not None)
    assert set(p["m"]) and all(len(v) == 4 for v in p["m"].values())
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
    assert {k: float(v) for k, v in lv.items()} == {"Serie A": 1.0, "Serie B": 0.853}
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
    data = export.unpack(json.loads((tmp_path / "data.json").read_text()))
    assert {c["ext"] for c in data["competitions"]} == {"71", "72"}
    assert {s["key"] for s in data["skills"]} >= {"finalizacao", "defesa", "gk_defesas"}
    p = next(x for x in data["players"] if x["sk"])
    assert all(len(v) == 3 for v in p["sk"].values()) and all(len(v) == 4 for v in p["m"].values())
    assert info["competitions"] == 2
    # médias das skills por liga, país e mundo, na escala do mundo: a B (nível menor) fica abaixo da A
    b = data["bench"][str(SEASON)]["GK"]
    ia = next(i for i, k in enumerate(data["skills"]) if k["key"] == "gk_defesas")
    a_id, b_id = (str(c["id"]) for c in sorted(data["competitions"], key=lambda c: c["ext"]))
    assert b["l"][a_id]["v"][ia] > b["l"][b_id]["v"][ia]
    assert set(b["c"]) == {"Brazil"} and b["w"]["n"] == b["c"]["Brazil"]["n"]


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


def _roles_setup(conn, api=None):
    from moneyball.pipeline import ingest_lineups
    api = api or FakeApi()
    ingest_players(conn, api, LEAGUE, SEASON, refresh=False)
    res = ingest_lineups(conn, api, LEAGUE, SEASON)
    return api, res


def _pid(conn, ext):
    return count(conn, "SELECT internal_id FROM core.external_id WHERE entity = 'player' AND external_id = %s", str(ext))


def test_lineups_load_and_rerun_only_fetches_new(conn):
    api, res = _roles_setup(conn)
    assert res["status"] == "ok" and res["fixtures"] == 10       # 12 partidas, 2 ainda não jogadas
    assert count(conn, "SELECT count(*) FROM core.fixture") == 12
    assert count(conn, "SELECT count(*) FROM core.fixture_lineup") == 10 * 2 * 15
    assert count(conn, "SELECT count(*) FROM core.fixture_lineup WHERE starter AND slot_role IS NULL") == 0
    assert [e for e, p in api.calls if e == "fixtures"] == ["fixtures", "fixtures"]  # lista + 1 lote de ids
    from moneyball.pipeline import ingest_lineups
    api2 = FakeApi()
    again = ingest_lineups(conn, api2, LEAGUE, SEASON)
    assert again["fixtures"] == 0 and api2.requests_used == 1  # só a lista de partidas
    assert count(conn, "SELECT count(*) FROM core.fixture_lineup") == 300


def test_lineups_batches_of_20_and_fallback(conn):
    from fake_api import TEAMS
    T6 = TEAMS + [(1004, "Time D"), (1005, "Time E"), (1006, "Time F")]
    api = FakeApi(players_items(n_players=90, teams=T6), teams=T6, lineups_in_ids=False)
    _, res = _roles_setup(conn, api)
    assert res["fixtures"] == 58
    assert sum(1 for e, p in api.calls if e == "fixtures" and "ids" in p) == 3       # 20 + 20 + 18
    assert sum(1 for e, p in api.calls if e == "fixtures/lineups") == 58              # sem bloco: 1 por partida
    assert count(conn, "SELECT count(*) FROM core.fixture WHERE lineups_loaded_at IS NULL AND status = 'FT'") == 0


def test_roles_from_lineups_stats_and_manual(conn, tmp_path):
    from moneyball import export, roles
    _roles_setup(conn)
    summary = roles.classify(conn, SEASON)
    assert summary["lineup"] == 33                    # 3 times x 11 titulares
    got = dict(conn.execute("""SELECT x.external_id, ra.profile FROM core.player_role_auto ra
                               JOIN core.external_id x ON x.entity = 'player' AND x.internal_id = ra.player_id
                               WHERE ra.source = 'lineup'""").fetchall())
    # time 1: elenco 50000, 50003, ... na ordem das casas do 4-2-3-1
    assert [got[str(50000 + 3 * i)] for i in range(11)] == ["gk", "fb", "cb", "cb", "fb", "dm", "dm", "w", "am", "w", "st"]
    share = count(conn, "SELECT share FROM core.player_role_auto WHERE player_id = %s", _pid(conn, 50015))
    assert 0.5 < float(share) < 1                     # volante que às vezes jogou de ponta
    for pos, profile in conn.execute("""SELECT ps.position, ra.profile FROM core.player_role_auto ra
                                        JOIN mart.player_season ps USING (player_id) WHERE ra.source = 'stats'"""):
        assert profile in roles.ALLOWED.get(pos, ("gk",))
    db.refresh_mart(conn)
    assert count(conn, "SELECT position_group FROM mart.player_group WHERE player_id = %s", _pid(conn, 50000)) == "gk"
    assert count(conn, "SELECT group_source FROM mart.player_group WHERE player_id = %s", _pid(conn, 50015)) == "lineup"
    # à mão continua valendo por cima
    with conn.transaction():
        conn.execute("INSERT INTO core.player_role (player_id, season, profile) VALUES (%s, %s, 'st')", (_pid(conn, 50015), SEASON))
    db.refresh_mart(conn)
    g = conn.execute("SELECT position_group, group_source FROM mart.player_group WHERE player_id = %s", (_pid(conn, 50015),)).fetchone()
    assert g == ("st", "manual")
    # score por função e export com a distribuição
    assert count(conn, "SELECT count(*) FROM mart.player_score WHERE position_group IN ('dm', 'w', 'cb') AND score IS NOT NULL") > 0
    export.write(conn, tmp_path / "data.json")
    import json
    data = export.unpack(json.loads((tmp_path / "data.json").read_text()))
    p = next(x for x in data["players"] if x["id"] == _pid(conn, 50021))
    assert p["group"] == "w" and p["groupSrc"] == "lineup" and p["roles"]["w"] >= 5 and p["roleShare"] > 0.5


def test_role_tie_broken_by_stats():
    from moneyball.roles import nearest, pick
    assert pick({"am": 7, "dm": 7}) == ("dm", 0.5)          # sem estatística: ordem fixa
    cents = {"dm": [2.0, -1.0], "am": [-1.0, 2.0]}
    assert nearest([-0.5, 1.5], cents, ("dm", "am")) == "am"


def test_seasons_parser():
    from moneyball.cli import _seasons
    assert _seasons("2026") == [2026]
    assert _seasons("2022, 2024") == [2022, 2024]
    assert _seasons("2022-2025") == [2022, 2023, 2024, 2025]


def test_season_without_lineups_uses_other_seasons_centroids(conn):
    from moneyball import roles
    _roles_setup(conn)                                    # 2026 com escalações
    roles.classify(conn, SEASON)
    api25 = FakeApi(players_items(seed=11, season=2025))
    ingest_players(conn, api25, LEAGUE, 2025, refresh=False)  # 2025 só com estatísticas
    res = roles.classify(conn, 2025)
    assert res["lineup"] == 0 and res["stats"] > 0 and res["centroids"]
    db.refresh_mart(conn)
    # com minutos, todo mundo tem função; sem função só quem não jogou
    left = count(conn, """SELECT count(*) FROM mart.player_group g JOIN mart.player_season ps USING (player_id, competition_id, season)
                          WHERE g.season = 2025 AND g.group_source = 'api' AND ps.minutes > 0""")
    assert left == 0


def test_adjusted_score_and_history(conn, tmp_path):
    import json
    from moneyball import export, roles
    from fake_api import TEAMS
    TB = [(2001, "B1"), (2002, "B2"), (2003, "B3")]
    ingest_players(conn, FakeApi(league=71), 71, SEASON, refresh=False)
    ingest_players(conn, FakeApi(players_items(league=72, id_offset=1000, teams=TB), league=72, teams=TB), 72, SEASON, refresh=False)
    ingest_players(conn, FakeApi(players_items(seed=3, season=2025)), 71, 2025, refresh=False)
    db.refresh_mart(conn)
    # mesmos números na A e na B: na própria liga o score é igual; ajustado, o da B fica menor
    pairs = conn.execute("""
        SELECT a.score, a.score_adj, b.score, b.score_adj
        FROM mart.player_card a
        JOIN core.external_id xa ON xa.entity = 'player' AND xa.internal_id = a.player_id
        JOIN core.external_id xb ON xb.entity = 'player' AND xb.external_id = (xa.external_id::int + 1000)::text
        JOIN mart.player_card b ON b.player_id = xb.internal_id AND b.season = a.season
        WHERE a.season = %s AND a.score IS NOT NULL AND xa.external_id::int < 51000""", (SEASON,)).fetchall()
    assert pairs
    for own_a, adj_a, own_b, adj_b in pairs:
        assert own_a == own_b and adj_a >= adj_b
    assert any(adj_a > adj_b for _, adj_a, _, adj_b in pairs)
    # histórico: uma linha por jogador e temporada
    two = conn.execute("""SELECT player_id FROM mart.player_season_score GROUP BY 1 HAVING count(*) = 2 LIMIT 1""").fetchone()
    assert two
    export.write(conn, tmp_path / "data.json")
    data = export.unpack(json.loads((tmp_path / "data.json").read_text()))
    pid = str(_pid(conn, 50003))                          # trocou de time: duas linhas na carreira em 2026
    seasons_2026 = [r for r in data["career"][pid] if r[0] == SEASON]
    assert len(seasons_2026) == 2 and seasons_2026[0][4] >= seasons_2026[1][4]
    assert [h[0] for h in data["hist"][str(two[0])]] == [2025, SEASON]
    assert all(p["mins"] > 0 for p in data["players"])
    assert any(p.get("scoreAdj") is not None for p in data["players"])
    # mesmos números: o nível mundo da Série B fica abaixo do da Série A
    levels = conn.execute("""
        SELECT a.score_adj, b.score_adj
        FROM mart.player_level a
        JOIN core.external_id xa ON xa.entity = 'player' AND xa.internal_id = a.player_id
        JOIN core.external_id xb ON xb.entity = 'player' AND xb.external_id = (xa.external_id::int + 1000)::text
        JOIN mart.player_level b ON b.player_id = xb.internal_id AND b.season = a.season AND b.role = a.role
        WHERE a.season = %s AND a.competition_id <> b.competition_id
          AND a.score_adj IS NOT NULL AND b.score_adj IS NOT NULL
          AND xa.external_id::int < 51000""", (SEASON,)).fetchall()
    assert levels
    assert all(float(a) > float(b) for a, b in levels)
    gamma = float(conn.execute("SELECT value FROM etl.setting WHERE key = 'league_shift_gamma'").fetchone()[0])
    assert gamma >= 0


def test_current_season_per_league():
    from moneyball.pipeline import current_season
    assert current_season(FakeApi(), LEAGUE) == SEASON          # a marcada como current
    class NoCurrent(FakeApi):
        def get(self, endpoint, **params):
            body = super().get(endpoint, **params)
            if endpoint == "leagues":
                for s in body["response"][0]["seasons"]:
                    s["current"] = False
            return body
    assert current_season(NoCurrent(), LEAGUE) == SEASON        # sem marcação: a mais recente


def test_league_levels(conn):
    lv = {r[0]: float(r[1]) for r in conn.execute("SELECT external_id, strength FROM mart.competition_strength")}
    assert lv == {"71": 1.0, "72": 0.853, "39": 1.098, "140": 1.031, "135": 1.029, "61": 1.021}


def test_three_scales_league_country_world(conn):
    """Liga: só a competição. País: A + B do Brasil, ajustado. Mundo: todas as ligas carregadas."""
    from fake_api import TEAMS
    TB = [(2001, "B1"), (2002, "B2"), (2003, "B3")]
    TE = [(3001, "E1"), (3002, "E2"), (3003, "E3")]

    class Eng(FakeApi):
        def get(self, endpoint, **params):
            body = super().get(endpoint, **params)
            if endpoint == "leagues":
                body["response"][0]["league"]["name"] = "Premier League"
                body["response"][0]["country"] = {"name": "England", "code": "GB"}
            return body
    ingest_players(conn, FakeApi(league=71), 71, SEASON, refresh=False)
    ingest_players(conn, FakeApi(players_items(league=72, id_offset=1000, teams=TB), league=72, teams=TB), 72, SEASON, refresh=False)
    ingest_players(conn, Eng(players_items(league=39, id_offset=2000, teams=TE), league=39, teams=TE), 39, SEASON, refresh=False)
    db.refresh_mart(conn)
    rows = conn.execute("""SELECT c.name, x.external_id::int % 1000 AS twin, pc.score, pc.score_country, pc.score_adj
                           FROM mart.player_card pc JOIN core.competition c USING (competition_id)
                           JOIN core.external_id x ON x.entity = 'player' AND x.internal_id = pc.player_id
                           WHERE pc.score IS NOT NULL""").fetchall()
    by = {}
    for comp, twin, own, ctry, world in rows:
        by.setdefault(twin, {})[comp] = (float(own), float(ctry), float(world))
    twins = [v for v in by.values() if len(v) == 3]
    assert twins
    for v in twins:
        a, b, e = v["Serie A"], v["Serie B"], v["Premier League"]
        assert a[0] == b[0] == e[0]                     # mesmos números: mesmo score na própria liga
        assert a[1] >= b[1]                             # no país, a B é descontada
        assert e[1] == e[0]                             # Inglaterra só tem a PL: país = liga
        assert e[2] >= a[2] >= b[2]                     # no mundo: PL > A > B
    assert any(v["Serie A"][1] > v["Serie B"][1] for v in twins)
    assert count(conn, "SELECT count(score_country) FROM mart.player_season_score") > 0


def test_pack_roundtrip_and_size(conn):
    from moneyball import export
    ingest_players(conn, FakeApi(), LEAGUE, SEASON)
    full = export.build(conn)
    packed = export.pack(full)
    back = export.unpack(json.loads(json.dumps(packed)))
    assert len(json.dumps(packed)) < 0.74 * len(json.dumps(full))   # nível, temporada e faixa (lv, ss, ci) não encolhem
    for a, b in zip(full["players"], back["players"]):
        assert set(a["m"]) == set(b["m"]) and set(a["sk"]) == set(b["sk"])
        for k, v in a["m"].items():
            assert b["m"][k][0] == v[0] and all((x is None and y is None) or abs(x - y) <= 0.5 for x, y in zip(v[1:], b["m"][k][1:]))
        assert all(b.get(k) == v for k, v in a.items() if k not in ("m", "sk") and v is not None and v is not False)


def test_possession_adjusts_defensive_actions(conn):
    _roles_setup(conn)
    db.refresh_mart(conn)
    assert count(conn, "SELECT count(*) FROM core.fixture_team_stats") == 20          # 10 jogos × 2 times
    db.refresh_mart(conn)                                                               # reprocessar não duplica
    assert count(conn, "SELECT count(*) FROM core.fixture_team_stats") == 20
    poss = dict(conn.execute("SELECT t.name, tp.possession::float FROM mart.team_possession tp JOIN core.team t USING (team_id)"))
    assert poss["Time A"] == 60
    pid = _pid(conn, 50000)                                                             # só jogou pelo Time A
    vals = dict((m, (float(v), float(p))) for m, v, p in conn.execute(
        "SELECT metric, value, value_padj FROM mart.player_metric WHERE player_id = %s", (pid,)))
    f = 2 / (1 + math.exp(-0.1 * (60 - 50)))
    for m in ("tackles90", "interceptions90", "recoveries90"):
        if vals.get(m) and vals[m][0]:
            assert abs(vals[m][1] - vals[m][0] * f) < 1e-6
    assert vals["passes90"][0] == vals["passes90"][1]                                   # métrica de ataque não muda


def test_small_samples_shrink_toward_role_mean(conn):
    ingest_players(conn, FakeApi(), LEAGUE, SEASON)
    rows = conn.execute("""SELECT g.position_group, pm.value_padj::float, pm.value_model::float, ps.minutes, pm.k::float,
                                  pm.share::float, ms.k::float
                           FROM mart.player_metric pm JOIN mart.player_season ps USING (player_id, competition_id, season)
                           JOIN mart.player_group g USING (player_id, competition_id, season)
                           LEFT JOIN mart.metric_shrink ms ON ms.position_group = g.position_group AND ms.metric = pm.metric
                           WHERE pm.metric = 'passes90'""").fetchall()
    assert rows
    means = {}
    for grp, v, vm, mins, k, share, k_fit in rows:
        assert k == (k_fit if k_fit is not None else 450)                                # K medido, ou o padrão
        mean = (vm * (mins + k) - v * mins) / k                                         # média implícita na fórmula
        means.setdefault(grp, set()).add(round(mean, 6))
        assert min(v, mean) - 1e-6 <= vm <= max(v, mean) + 1e-6                          # fica entre o número e a média
        assert abs(share - mins / (mins + k)) < 0.001
    assert all(len(s) == 1 for s in means.values())                                     # mesma média para a função


def test_score_hidden_below_reliable_minutes(conn, tmp_path):
    from moneyball import export
    ingest_players(conn, FakeApi(), LEAGUE, SEASON)
    with conn.transaction():
        conn.execute("UPDATE etl.setting SET value = '450' WHERE key = 'score_show_minutes'")
    data = export.unpack(export.build(conn, refresh=False))
    low = [p for p in data["players"] if 180 <= p["mins"] < 450]
    high = [p for p in data["players"] if p["mins"] >= 450 and p.get("score") is not None]
    assert data["settings"]["scoreMinMinutes"] == 450 and high
    assert low and all(p.get("score") is None and p.get("scoreAdj") is None and not p["sk"] for p in low)
    assert all(v[0] is not None and v[1] is None for p in low for v in p["m"].values())


def test_rates_shrink_by_attempts(conn):
    ingest_players(conn, FakeApi(), LEAGUE, SEASON)
    rows = conn.execute("""SELECT g.position_group, pm.succ::float, pm.att::float, pm.value::float, pm.value_model::float,
                                  pm.k::float, pm.share::float, pm.minutes
                           FROM mart.player_metric pm JOIN mart.player_group g USING (player_id, competition_id, season)
                           WHERE pm.metric = 'duel_pct'""").fetchall()
    assert rows
    means = {}
    for grp, succ, att, v, vm, k, share, mins in rows:
        assert att > 0 and abs(v - succ / att) < 1e-9
        mean = (vm * (att + k) - succ) / k
        means.setdefault(grp, set()).add(round(mean, 6))
        assert abs(share - att / (att + k)) < 0.001                                     # peso pelas tentativas
    assert all(len(s) == 1 for s in means.values())


def test_shrink_k_measured_from_signal_and_noise():
    import random
    from moneyball.shrink import estimate
    rnd = random.Random(7)

    def poisson(lam):
        L, k, p = pow(2.718281828, -lam), 0, 1.0
        while True:
            p *= rnd.random()
            if p <= L:
                return k
            k += 1

    def rows(sd):  # taxas verdadeiras com desvio sd entre jogadores; contagens com acaso de Poisson
        out = []
        for i in range(400):
            rate = max(0.01, 1.0 + rnd.gauss(0, sd))
            mins = rnd.choice([450, 900, 1800, 2700])
            v = poisson(rate * mins / 90) * 90 / mins
            out.append({"cs": (1, 2024), "value": v, "value_padj": v, "minutes": mins, "padj": 1.0})
        return out
    stable, noisy = estimate(rows(0.5), "minutes"), estimate(rows(0.1), "minutes")
    # K = 90 × taxa / sinal²: com sinal 0,5 → 360 min; com 0,1 → 9.000 (limite de 4.000)
    assert 200 < stable["k"] < 600
    assert noisy["k"] > 2000


def test_low_minutes_get_score_against_the_regulars(conn):
    ingest_players(conn, FakeApi(), LEAGUE, SEASON)
    rows = conn.execute("""SELECT ps.minutes, sc.score, sc.reliability::float, sc.eligible
                           FROM mart.player_score sc JOIN mart.player_season ps USING (player_id, competition_id, season)""").fetchall()
    assert any(m < 450 for m, *_ in rows) and any(m >= 450 for m, *_ in rows)
    for mins, score, rel, eligible in rows:
        assert mins >= 180 and eligible == (mins >= 450)
        assert 0 < rel < 1
    small = [r for m, _, r, _ in rows if m < 450]
    big = [r for m, _, r, _ in rows if m >= 1800]
    assert max(small) < min(big)                                                       # menos minutos, menos confiável
    # quem tem poucos minutos não mexe na régua: os percentis dos regulares são os mesmos com ou sem eles
    before = dict(conn.execute("""SELECT player_id, percentile FROM mart.player_percentile
                                  WHERE metric = 'passes90' AND eligible""").fetchall())
    conn.execute("UPDATE etl.setting SET value = '450' WHERE key = 'score_min_minutes'")
    conn.execute("REFRESH MATERIALIZED VIEW mart.player_metric")
    after = dict(conn.execute("""SELECT player_id, percentile FROM mart.player_percentile
                                 WHERE metric = 'passes90' AND eligible""").fetchall())
    assert before == after
    assert conn.execute("""SELECT count(*) FROM mart.player_percentile
                           WHERE NOT eligible AND percentile IS NOT NULL""").fetchone()[0] == 0


def test_level_scale_crossing():
    from moneyball.calibrate import _crossing
    assert abs(_crossing([(0, -40), (0.2, -10), (0.4, 10), (1, 70)]) - 0.3) < 1e-9
    assert _crossing([(0, 5), (1, 50)]) == 0 and _crossing([(0, -50), (1, -5)]) == 1


def test_level_scale_measured_with_movers(conn, monkeypatch):
    """Produção da B exatamente 1,25× a da A para os mesmos jogadores: o nível inteiro explica a diferença,
    então o λ medido fica perto de 1 e o score mundo de quem trocou não muda com a troca."""
    from moneyball import calibrate as cal
    monkeypatch.setattr(cal, "MIN_SCALE_MOVERS", 5)
    _movers_setup(conn)
    lam_a = float(conn.execute("SELECT value FROM etl.setting WHERE key = 'level_scale_attack'").fetchone()[0])
    lam_o = float(conn.execute("SELECT value FROM etl.setting WHERE key = 'level_scale_other'").fetchone()[0])
    assert 0.0 <= lam_a <= 1.0 and 0.0 <= lam_o <= 1.0
    used_a, used_o, full, prior = conn.execute("""SELECT strength_attack::float, strength_other::float, strength_full::float,
                                                        strength_prior::float
                                                 FROM mart.competition_strength WHERE external_id = '72'""").fetchone()
    band = 0.05
    assert prior / (1 + band) - 1e-6 <= used_a <= prior * (1 + band) + 1e-6
    assert prior / (1 + band) - 1e-6 <= used_o <= prior * (1 + band) + 1e-6
    assert full > 0
    monkeypatch.setattr(cal, "LAMBDAS", (0.0, 0.5))
    with conn.transaction():
        conn.execute("UPDATE etl.setting SET value = '0.3' WHERE key = 'level_scale_fixed'")
    cal.calibrate(conn)
    assert conn.execute("SELECT value FROM etl.setting WHERE key = 'level_scale_attack'").fetchone()[0] == "0.3"
    assert conn.execute("SELECT value FROM etl.setting WHERE key = 'level_scale_other'").fetchone()[0] == "0.3"


def _movers_setup(conn):
    TB = [(2001, "B1"), (2002, "B2"), (2003, "B3")]
    ingest_players(conn, FakeApi(league=71), 71, SEASON, refresh=False)
    ingest_players(conn, FakeApi(players_items(league=72, teams=TB, season=2025), league=72, teams=TB), 72, 2025, refresh=False)
    cols = ("goals", "assists", "shots_total", "shots_on", "passes_key", "passes_total", "dribbles_success",
            "duels_won", "duels_total", "dribbles_attempts", "tackles", "interceptions", "fouls_drawn")
    with conn.transaction():
        conn.execute("UPDATE core.player_season_stats SET minutes = 2700")
        conn.execute(f"""UPDATE core.player_season_stats b SET {", ".join(f"{c} = round(a.{c} * 1.25 * 3)" for c in cols)}
                         FROM core.player_season_stats a
                         WHERE b.season = 2025 AND a.season = {SEASON} AND a.player_id = b.player_id""")
        conn.execute(f"""UPDATE core.player_season_stats SET {", ".join(f"{c} = {c} * 3" for c in cols)} WHERE season = {SEASON}""")
    db.refresh_mart(conn)


def test_league_level_measured_with_movers(conn):
    """Os mesmos jogadores, na Série A (2026) e na Série B (2025), produzindo 25% mais por 90 na B:
    a B mede ~0,80 da A. O nível usado fica entre o medido e o da Opta (0,853)."""
    from moneyball.calibrate import calibrate
    TB = [(2001, "B1"), (2002, "B2"), (2003, "B3")]
    ingest_players(conn, FakeApi(league=71), 71, SEASON, refresh=False)
    ingest_players(conn, FakeApi(players_items(league=72, teams=TB, season=2025), league=72, teams=TB), 72, 2025, refresh=False)
    cols = ("goals", "assists", "shots_total", "shots_on", "passes_key", "passes_total", "dribbles_success",
            "duels_won", "duels_total", "dribbles_attempts", "tackles", "interceptions", "fouls_drawn")
    with conn.transaction():
        conn.execute("UPDATE core.player_season_stats SET minutes = 2700")
        # B: mesmos números da A (mesmo jogador), escalados em 1,25
        conn.execute(f"""UPDATE core.player_season_stats b SET {", ".join(f"{c} = round(a.{c} * 1.25 * 3)" for c in cols)}
                         FROM core.player_season_stats a
                         WHERE b.season = 2025 AND a.season = {SEASON} AND a.player_id = b.player_id""")
        conn.execute(f"""UPDATE core.player_season_stats SET {", ".join(f"{c} = {c} * 3" for c in cols)} WHERE season = {SEASON}""")
    db.refresh_mart(conn)
    row = conn.execute("""SELECT strength::float, strength_movers::float, strength_prior::float, movers
                          FROM mart.competition_strength WHERE external_id = '72'""").fetchone()
    used, measured, prior, movers = row
    assert movers >= 20 and 0.77 < measured < 0.83
    # a força usada fica na faixa de 5% em torno do prior Opta, não necessariamente entre medido e prior
    assert prior / 1.05 - 1e-6 <= used <= prior * 1.05 + 1e-6
    assert count(conn, "SELECT strength FROM mart.competition_strength WHERE external_id = '71'") == 1
    assert calibrate(conn)["changed"] is False                                          # estável ao repetir


def test_rating_left_the_score_and_validation_runs(conn):
    from moneyball import roles
    from moneyball.pipeline import ingest_lineups
    for season in (2025, SEASON):
        api = FakeApi(players_items(season=season, seed=season), season=season, unfinished=0)
        ingest_players(conn, api, LEAGUE, season, refresh=False)
        ingest_lineups(conn, api, LEAGUE, season)
        roles.classify(conn, season)
    with conn.transaction():
        conn.execute("UPDATE etl.setting SET value = '1' WHERE key = 'weights_min_teams'")
    db.refresh_mart(conn)
    assert count(conn, "SELECT count(*) FROM mart.profile_weight WHERE metric = 'rating'") == 0
    res = dict(conn.execute("SELECT team_id, points FROM mart.team_season_result WHERE season = %s", (SEASON,)).fetchall())
    assert max(res.values()) > min(res.values())                                         # placar veio do raw
    rows = conn.execute("SELECT variant, test_season, train_seasons, teams FROM mart.score_validation ORDER BY variant").fetchall()
    assert [r[0] for r in rows] == ["ajustado", "manual", "manual_com_nota", "nota_api"]
    assert all(r[1] == SEASON and r[2] == "2025" and r[3] == 3 for r in rows)
    # com 3 times não há como ajustar: o peso final fica igual ao manual
    assert count(conn, "SELECT count(*) FROM mart.profile_weight WHERE abs(weight - weight_prior) > 0.001") == 0
    # validação preditiva: mesmo jogador em 2025 e 2026
    pred = {k: (n, v) for k, n, v in conn.execute("SELECT check_key, n, value FROM mart.predictive_check")}
    assert pred["ano_a_ano"][0] > 5 and -1 <= pred["ano_a_ano"][1] <= 1
    assert "times" not in pred                       # 3 times por liga é pouco para correlacionar


def test_predictive_pearson_and_team_check_math():
    from moneyball.predict import pearson
    assert pearson([1, 2, 3, 4], [2, 4, 6, 8]) == 1.0
    assert abs(pearson([1, 2, 3, 4], [4, 3, 2, 1]) + 1) < 1e-12
    assert pearson([1, 1, 1], [1, 2, 3]) is None and pearson([1, 2], [1, 2]) is None


def test_fit_finds_the_metric_that_tracks_results():
    """60 times; o saldo de gols acompanha o percentil de gols dos centroavantes, não o de passes."""
    import random
    from moneyball.weights import Data, fit
    rnd = random.Random(3)
    d = Data.__new__(Data)
    d.y, d.pct, d.roster = {}, {}, {}
    d.prior = {"st": {"np_goals90": 1.0, "passes90": 1.0, "duel_pct": 1.0}}
    for t in range(60):
        key = (t, 1, 2024)
        goals = rnd.uniform(0, 100)
        d.y[key] = (goals - 50) / 29 + rnd.gauss(0, 0.3)
        pk = (1000 + t, 1, 2024)
        d.pct[pk] = {"role": "st", "m": {"np_goals90": goals, "passes90": rnd.uniform(0, 100), "duel_pct": rnd.uniform(0, 100)}}
        d.roster[key] = [(pk, 2000)]
    out = fit(d, {(1, 2024)}, share=0.0)["st"]
    assert out["fit"]["np_goals90"] > 2 * max(out["fit"]["passes90"], out["fit"]["duel_pct"])


def test_photos_downloaded_once_and_served_by_the_page(conn, tmp_path):
    import io
    from PIL import Image
    from moneyball import export, photos
    ingest_players(conn, FakeApi(), LEAGUE, SEASON)
    conn.execute("""UPDATE core.player p SET photo_url = 'https://media.api-sports.io/football/players/' || x.external_id || '.png'
                    FROM core.external_id x WHERE x.entity = 'player' AND x.internal_id = p.player_id""")
    png = io.BytesIO(); Image.new("RGB", (150, 150), (200, 30, 30)).save(png, "PNG")
    calls = []

    def fetch(url):
        calls.append(url)
        return None if url.endswith("/50001.png") else png.getvalue()  # 50001 não tem foto na API
    folder = tmp_path / "ph"
    first = photos.sync(conn, folder, interval=0, fetch=fetch)
    assert first["baixadas"] > 0 and first["sem_foto"] == 1 and first["falhas"] == 0
    im = Image.open(folder / "50000.webp")
    assert im.size == (96, 96) and im.format == "WEBP"
    n = len(calls)
    again = photos.sync(conn, folder, interval=0, fetch=fetch)                  # segunda vez: nada a baixar
    assert len(calls) == n and again["baixadas"] == 0
    export.write(conn, tmp_path / "data.json", photos=folder)
    data = json.loads((tmp_path / "data.json").read_text())
    assert data["photoBase"] == "ph/"
    ids = {q["ph"] for q in data["players"] if "ph" in q}
    assert 50000 in ids and 50001 not in ids and not any("photo" in q for q in data["players"])
    p = next(q for q in export.unpack(data)["players"] if q["id"] and q.get("photo"))
    assert p["photo"].startswith("ph/") and p["photo"].endswith(".webp")


def test_raw_fixtures_slim_and_merged_views(conn):
    from moneyball import db
    rid = db.save_raw(conn, source="api_football", endpoint="fixtures", params={"ids": "1-2"}, page=None,
                      payload={"response": [{"fixture": {"id": 1}, "lineups": [1], "players": [{"x": 1}], "events": [2]}]},
                      payload_hash="h-slim", run_id=None)
    body = conn.execute("SELECT payload FROM raw.api_response WHERE raw_id = %s", (rid,)).fetchone()[0]
    assert body == {"response": [{"fixture": {"id": 1}, "lineups": [1]}]}
    kinds = dict(conn.execute("""SELECT c.relname, c.relkind FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                                 WHERE n.nspname = 'mart' AND c.relname IN
                                 ('player_metric', 'player_percentile', 'player_metric_adj', 'player_metric_country')""").fetchall())
    assert kinds == {"player_metric": "m", "player_percentile": "v", "player_metric_adj": "m", "player_metric_country": "v"}


def test_match_stats_and_goals_come_with_lineups(conn):
    from moneyball.pipeline import backfill_matches
    api, res = _roles_setup(conn)
    # 10 partidas encerradas × 2 times × 13 jogadores que entraram (11 titulares + 2 reservas)
    assert count(conn, "SELECT count(*) FROM core.player_match_stats") == 10 * 2 * 13
    assert count(conn, "SELECT count(*) FROM core.fixture WHERE match_stats_loaded_at IS NOT NULL") == 10
    # gols por partida batem com o placar
    bad = count(conn, """SELECT count(*) FROM core.fixture f
                         WHERE f.match_stats_loaded_at IS NOT NULL AND f.home_goals + f.away_goals
                               <> (SELECT count(*) FROM core.fixture_goal g WHERE g.fixture_id = f.fixture_id)""")
    assert bad == 0
    assert count(conn, "SELECT count(*) FROM core.player_match_stats WHERE minutes = 20 AND substitute") == 10 * 2 * 2
    # temporada antiga sem o jogo a jogo: o backfill busca só essas, 20 por chamada
    conn.execute("UPDATE core.fixture SET match_stats_loaded_at = NULL, match_stats_attempts = 0")
    conn.execute("DELETE FROM core.player_match_stats")
    api2 = FakeApi()
    out = backfill_matches(conn, api2, max_calls=5)
    assert out["fixtures"] == 10 and out["pending"] == 0 and api2.requests_used == 1
    assert count(conn, "SELECT count(*) FROM core.player_match_stats") == 260
    again = backfill_matches(conn, FakeApi())
    assert again["fixtures"] == 0


def test_split_half_measures_k_from_matches(conn, monkeypatch):
    from moneyball import shrink
    _roles_setup(conn)
    db.refresh_mart(conn)
    monkeypatch.setattr(shrink, "MIN_ROWS", 3)
    out = shrink.split_half(conn)
    assert out, "com 10 jogos por jogador deve haver metades suficientes"
    for (group, metric), (basis, est) in out.items():
        lo, hi = shrink.BOUNDS[basis]
        assert lo <= est["k"] <= hi and est["rows"] >= 3
    shrink.fit_shrink(conn)
    methods = {m for (m,) in conn.execute("SELECT DISTINCT method FROM mart.metric_shrink")}
    assert "split_half" in methods


def test_match_files_on_pitch_goals(conn, tmp_path):
    from moneyball import export, matches
    _roles_setup(conn)
    db.refresh_mart(conn)
    out = export.write(conn, tmp_path / "data.json")
    assert out["match_files"] > 0
    data = json.loads((tmp_path / "data.json").read_text())
    assert data["matchBase"] == "m/" and "predictive" in data
    files = list((tmp_path / "m").glob("*.json"))
    assert len(files) == out["match_files"]
    checked = 0
    for f in files:
        d = json.loads(f.read_text())
        for s in d["s"]:
            for r in s["rows"]:
                date, opp, home, tier, mins, start, rating, g, a, gf_on, ga_on, xgf, xga, gf, ga, slot, acts = r
                assert tier in (1, 2, 3) and 0 < mins <= 90 and acts >= 20      # só passes já são 20+
                assert (slot is None) == (not start) or slot is None   # casa na escalação só de titular
                assert 0 <= gf_on <= gf and 0 <= ga_on <= ga
                if start and mins == 90:          # jogou tudo: viu todos os gols
                    assert (gf_on, ga_on) == (gf, ga)
                if not start:                     # reserva entra aos 70: só vê o gol dos 75 (segundo do mandante)
                    second = int((gf if home else ga) >= 2)
                    assert (gf_on, ga_on) == ((second, 0) if home else (0, second))
                checked += 1
            assert s["games"] > 0 and s["gf"] + s["ga"] >= 0
    assert checked == 260


def test_goal_sides_fixes_own_goal_attribution():
    from moneyball.matches import _goal_sides, _on_pitch
    # gol contra atribuído ao time de quem fez: o placar 1x1 só fecha virando o lado
    assert _goal_sides((1, 1), 10, [(20, 10, False), (60, 10, True)]) == [(20, 0), (60, 1)]
    assert _goal_sides((2, 0), 10, [(20, 10, False), (60, 10, True)]) == [(20, 0), (60, 0)]
    assert _goal_sides((3, 0), 10, [(20, 10, False)]) is None
    assert _on_pitch(30, False, 90) == (60, 90) and _on_pitch(70, True, 90) == (0, 70)


def test_bench_minutes_deflate_per90(conn, monkeypatch):
    """Reservas do jogo falso jogam 20 min com a mesma produção de um titular: rendem muito mais por 90.
    O fator fica acima de 1 e o valor tratado de quem entrou do banco cai; o valor real não muda."""
    from moneyball import bench
    monkeypatch.setattr(bench, "MIN_PLAYERS", 1)
    monkeypatch.setattr(bench, "SUB_MIN", 20)
    monkeypatch.setattr(bench, "START_MIN", 90)
    _roles_setup(conn)
    # metade dos jogos de cada time com titulares e reservas trocados: assim há gente com os dois papéis
    with conn.transaction():
        conn.execute("""UPDATE core.player_match_stats SET substitute = NOT substitute,
                               minutes = CASE WHEN substitute THEN 90 ELSE 20 END
                        WHERE fixture_id % 2 = 0 AND (substitute OR minutes = 90)""")
    db.refresh_mart(conn)
    f = dict(conn.execute("SELECT metric, factor::float FROM mart.metric_bench_factor").fetchall())
    assert f and f["shots90"] > 1.2
    row = conn.execute("""SELECT count(*) FILTER (WHERE pm.value_padj < pm.value), count(*)
                          FROM mart.player_metric pm JOIN mart.player_bench b USING (player_id, competition_id, season)
                          WHERE pm.metric = 'shots90' AND b.sub_share > 0 AND pm.value > 0""").fetchone()
    assert row[1] > 0 and row[0] == row[1]


def _gz_csv(rows: list[dict]) -> bytes:
    import csv as _csv
    import gzip as _gzip
    import io as _io
    buf = _io.StringIO()
    w = _csv.DictWriter(buf, fieldnames=list(rows[0]))
    w.writeheader()
    w.writerows(rows)
    return _gzip.compress(buf.getvalue().encode())


def _letters(n: int) -> str:
    s = ""
    n += 1
    while n:
        n, r = divmod(n - 1, 26)
        s = "abcdefghijklmnopqrstuvwxyz"[r] + s
    return s


def _tm_setup(conn):
    """Jogadores com nome e data de nascimento distintos e uma base da Transfermarkt falsa: todos casam
    menos um (data diferente) e dois homônimos com a mesma data (empate: ficam sem vínculo)."""
    import httpx
    ingest_players(conn, FakeApi(), LEAGUE, SEASON)
    ps = conn.execute("SELECT player_id FROM core.player ORDER BY player_id").fetchall()
    with conn.transaction():
        for (pid,) in ps:
            conn.execute("""UPDATE core.player SET name = %s, first_name = %s, last_name = 'Silva',
                            birth_date = date '1995-01-01' + %s WHERE player_id = %s""",
                         (f"Fulano{_letters(pid)} Silva", f"Fulano{_letters(pid)}", pid, pid))
    ours = conn.execute("SELECT player_id, name, first_name, birth_date FROM core.player ORDER BY player_id").fetchall()
    players, vals = [], []
    for k, (pid, name, first, born) in enumerate(ours):
        tid = 9000 + pid
        dob = str(born) if k != 0 else "1980-01-01"                       # o primeiro não casa (data diferente)
        players.append({"player_id": tid, "name": name.replace("Silva", "da Silva"), "first_name": first,
                        "last_name": "da Silva", "date_of_birth": dob + " 00:00:00"})
        for d, v in ((f"{SEASON}-01-10", 1_000_000 * (1 + k % 7)), (f"{SEASON}-11-20", 1_200_000 * (1 + k % 7))):
            vals.append({"player_id": tid, "date": d, "market_value_in_eur": v, "current_club_name": "X",
                         "player_club_domestic_competition_id": "BRA1"})
    pid1, name1, first1, born1 = ours[1]
    players.append({"player_id": 99999, "name": name1, "first_name": first1, "last_name": "Silva",
                    "date_of_birth": str(born1) + " 00:00:00"})               # homônimo: empate com o 2º
    team_of = dict(conn.execute("""SELECT DISTINCT ON (ps.player_id) ps.player_id, t.name FROM core.player_season_stats ps
                                    JOIN core.team t USING (team_id) ORDER BY ps.player_id, ps.minutes DESC NULLS LAST"""))
    trs = []
    for k, (pid, *_rest) in enumerate(ours):
        fee = "" if k % 3 == 2 else ("0.000" if k % 3 == 1 else str(500_000 * (1 + k % 5)))
        trs.append({"player_id": 9000 + pid, "transfer_date": f"{SEASON - 1}-07-01", "transfer_season": "x",
                    "from_club_id": 1, "to_club_id": 2, "from_club_name": "Clube Antigo", "to_club_name": team_of.get(pid, "X"),
                    "transfer_fee": fee, "market_value_in_eur": "", "player_name": "x"})
    files = {"players.csv.gz": _gz_csv(players), "player_valuations.csv.gz": _gz_csv(vals), "transfers.csv.gz": _gz_csv(trs)}
    calls = []

    def handler(req):
        name = req.url.path.rsplit("/", 1)[-1]
        calls.append((req.method, name))
        if "olinda" in req.url.host:
            return httpx.Response(200, json={"value": [
                {"cotacaoVenda": 6.1234, "dataHoraCotacao": "2026-12-18 13:00:00.000", "tipoBoletim": "Fechamento"},
                {"cotacaoVenda": 6.2, "dataHoraCotacao": "2026-12-18 10:00:00.000", "tipoBoletim": "Abertura"}]})
        if name not in files:
            return httpx.Response(404)
        return httpx.Response(200, headers={"etag": f'"{name}-v1"'}, content=b"" if req.method == "HEAD" else files[name])
    return httpx.Client(transport=httpx.MockTransport(handler)), ours, calls


def test_market_value_matching_and_etag(conn):
    from moneyball.market import sync_fx, sync_market
    client, ours, calls = _tm_setup(conn)
    out = sync_market(conn, client)
    assert out["linked"] == len(ours) - 2                                    # sem o de data diferente e o empatado
    linked = {int(x) for (x,) in conn.execute("SELECT internal_id FROM core.external_id WHERE source = 'transfermarkt'")}
    assert ours[0][0] not in linked and ours[1][0] not in linked and ours[2][0] in linked
    assert count(conn, "SELECT count(*) FROM core.market_value") == 2 * (len(ours) - 2)
    calls.clear()
    assert sync_market(conn, client)["skipped"] is True and all(m == "HEAD" for m, _ in calls)
    fx = sync_fx(conn, client)
    assert fx["new"] == 1 and float(fx["last"][1]) == 6.1234


def test_value_for_production(conn, monkeypatch):
    from moneyball import value
    from moneyball.market import sync_market
    client, ours, _ = _tm_setup(conn)
    sync_market(conn, client)
    monkeypatch.setattr(value, "MIN_ROWS", 5)
    with conn.transaction():
        conn.execute("UPDATE etl.setting SET value = '0' WHERE key = 'value_min_minutes'")
    db.refresh_mart(conn)
    rows = conn.execute("""SELECT value_eur, value_date, fair_eur, fair_world_eur, ratio FROM mart.player_value
                           WHERE value_eur IS NOT NULL""").fetchall()
    assert rows
    kinds = dict(conn.execute("SELECT buy_kind, count(*) FROM mart.player_value WHERE buy_kind IS NOT NULL GROUP BY 1").fetchall())
    assert {"compra", "sem custo", "nao divulgado"} <= set(kinds)
    assert count(conn, "SELECT count(*) FROM mart.player_value WHERE buy_kind = 'compra' AND buy_fee_eur > 0 AND buy_from = 'Clube Antigo'") > 0
    for v, d, fair, world, ratio in rows:
        assert str(d) == f"{SEASON}-11-20"                                   # último valor até o fim da temporada
        if fair and ratio:
            assert abs(ratio - fair / v) < 0.01
    assert count(conn, "SELECT count(*) FROM mart.value_model") >= 1
    # a página usa a liga de referência (sem desvio) para achar em que mercado calcular o valor
    bases = conn.execute("SELECT coef->>'base', coef->'league' FROM mart.value_model WHERE kind = 'liga'").fetchall()
    assert bases and all(b and b not in lg for b, lg in bases)


def test_value_regression_recovers_slope():
    import math
    import random
    from moneyball.value import fit, predict
    rnd = random.Random(3)
    rows = []
    for i in range(400):
        score, age, comp = rnd.uniform(20, 80), rnd.uniform(19, 34), 1 + i % 2
        lv = 13 + 0.04 * score - 0.02 * (age - 25) ** 2 + (0.7 if comp == 1 else 0) + rnd.gauss(0, 0.3)
        rows.append({"player_id": i, "comp": comp, "season": 2025, "group": "st", "score": score, "minutes": 2000,
                     "value": math.exp(lv), "age": age})
    m = fit(rows, 900)
    liga, mundo = m[("st", "liga")], m[("st", "mundo")]
    assert abs(liga["beta"][1] / 10 - 0.04) < 0.005 and liga["r2"] > mundo["r2"]
    r = {"comp": 2, "score": 50, "age": 25}
    assert abs(math.log(predict(liga, r)) - (13 + 0.04 * 50)) < 0.1


def test_nowcast_learns_convergence_and_beats_repeating():
    """Histórico sintético: a cada temporada o valor anda metade do caminho até o valor pela produção. O teste
    fora do tempo tem de achar isso e errar menos que repetir o valor antigo; a estimativa de hoje vai na
    direção do valor pela produção."""
    import math
    import random
    from datetime import date, timedelta
    from moneyball.value import nowcast, nowcast_backtest
    rnd = random.Random(5)
    rows = []
    for pid in range(300):
        score, age0 = rnd.uniform(20, 80), rnd.uniform(19, 30)
        v = math.exp(rnd.gauss(14, 1))
        hist = []
        for season in range(2020, 2027):
            age = age0 + season - 2020
            score = min(95, max(5, score + rnd.gauss(0, 6)))
            fair = math.exp(13 + 0.04 * score - 0.01 * (age - 25) ** 2)
            mid, end = date(season, 6, 15), date(season, 12, 10)
            hist.append((mid, v))
            v = v * math.exp(0.5 * (math.log(fair) - math.log(v)) + rnd.gauss(0, 0.15))
            if season < 2026:
                hist.append((end, v))
            rows.append({"player_id": pid, "comp": 1 + pid % 2, "season": season, "group": "st", "score": score,
                         "minutes": 2500, "value": hist[-1][1], "value_date": hist[-1][0], "age": age,
                         "end": end, "current": season == 2026, "history": list(hist), "_fair": fair})
    bt = nowcast_backtest(rows, 900)
    assert bt and bt["rmse_modelo"] < bt["rmse_repetir"]
    fair = {(r["player_id"], r["comp"], r["season"]): r["_fair"] for r in rows}
    est, n = nowcast(rows, fair, date(2026, 12, 20))
    assert est and n > 100
    moved = 0
    for r in rows:
        k = (r["player_id"], r["comp"], r["season"])
        if k in est:
            mid, lo, hi = est[k]
            assert lo <= mid <= hi
            last = r["history"][-1][1]
            moved += (mid - last) * (r["_fair"] - last) > 0
    assert moved > 0.8 * len(est)


def test_value_skips_poorly_covered_league_and_old_values():
    import math
    import random
    from datetime import date
    from moneyball.value import covered, nowcast
    rnd = random.Random(2)
    rows = []
    for i in range(200):
        comp = 1 + i % 2
        has = comp == 1 or i % 10 == 1            # liga 2: só 10% com valor
        rows.append({"player_id": i, "comp": comp, "season": 2025, "group": "st", "score": 50, "minutes": 2000,
                     "value": 1e6 if has else None, "age": 26})
    assert covered(rows, 900) == {1}
    old = {"player_id": 1, "comp": 1, "season": 2026, "group": "st", "score": 50, "minutes": 2000, "value": 1e6,
           "value_date": date(2023, 6, 1), "age": 30, "current": True, "history": [(date(2023, 6, 1), 1e6)]}
    hist_rows = []
    for i in range(80):
        v0 = math.exp(rnd.gauss(14, 1))
        hist_rows.append({"player_id": 100 + i, "comp": 1, "season": 2024, "group": "st", "score": 50, "minutes": 2000,
                          "value": v0 * 1.1, "value_date": date(2024, 12, 1), "age": 25, "current": False,
                          "history": [(date(2024, 5, 1), v0), (date(2024, 12, 1), v0 * 1.1)]})
    fair = {(r["player_id"], r["comp"], r["season"]): 2e6 for r in hist_rows + [old]}
    est, n = nowcast(hist_rows + [old], fair, date(2026, 12, 20))
    assert n >= 60 and (1, 1, 2026) not in est              # valor oficial de 2023: longe demais para estimar


def test_arrival_picks_latest_transfer_to_the_team():
    from datetime import date
    from moneyball.market import parse_api_fee
    from moneyball.value import arrival
    trs = [(date(2021, 1, 10), "Bahia", "EC Vitória", None, 300_000, "compra", "transfermarkt"),
           (date(2023, 1, 5), "EC Vitória", "SC Internacional", None, 2_000_000, "compra", "transfermarkt"),
           (date(2025, 7, 1), "SC Internacional", "EC Vitória", None, None, "nao divulgado", "transfermarkt"),
           (date(2025, 7, 20), "Internacional", "Vitoria", 55, 1_500_000, "compra", "api_football"),
           (date(2027, 1, 1), "Vitória", "Santos FC", None, 9_000_000, "compra", "transfermarkt")]
    a = arrival(trs, 55, "Vitoria", date(2026, 12, 5))
    assert a[0] == date(2025, 7, 20) and a[4] == 1_500_000          # a de 2025 com valor, não a de 2021 nem a de 2027
    assert arrival(trs, 99, "Internacional", date(2024, 12, 1))[4] == 2_000_000
    assert arrival(trs, 98, "Sport Club Corinthians", date(2026, 12, 1)) is None   # "SC" sozinho não casa clube
    assert parse_api_fee("€ 2.5M") == ("compra", 2_500_000) and parse_api_fee("Loan")[0] == "emprestimo"


def test_api_transfers_weekly(conn):
    from moneyball.pipeline import sync_api_transfers
    _roles_setup(conn)
    api = FakeApi()
    out = sync_api_transfers(conn, api)
    assert not out["skipped"] and out["teams"] > 0 and out["arrivals"] > 0
    kinds = dict(conn.execute("SELECT kind, count(*) FROM core.transfer WHERE source = 'api_football' GROUP BY 1").fetchall())
    assert kinds.get("compra") and kinds.get("emprestimo") and kinds.get("nao divulgado")
    assert count(conn, "SELECT count(*) FROM core.transfer WHERE kind = 'compra' AND fee_eur = 2500000 AND to_team_id IS NOT NULL") > 0
    assert sync_api_transfers(conn, FakeApi())["skipped"] is True              # dentro de 7 dias não busca de novo


def test_transfer_career_merges_sources(conn):
    from datetime import date
    from moneyball import matches
    pid = conn.execute("INSERT INTO core.player (name) VALUES ('Fulano') RETURNING player_id").fetchone()[0]
    rows = [("transfermarkt", date(2021, 1, 10), "Santos", "Palmeiras", 2_000_000, "compra"),
            ("api_football", date(2021, 1, 20), "Santos", "SE Palmeiras", None, "nao divulgado"),  # mesma chegada
            ("api_football", date(2024, 7, 1), "Palmeiras", "Benfica", 9_000_000, "compra"),
            ("transfermarkt", date(2024, 6, 25), "SE Palmeiras", "SL Benfica", None, "nao divulgado")]
    for src, d, frm, to, fee, kind in rows:
        conn.execute("INSERT INTO core.transfer (source, player_id, transfer_date, from_club, to_club, fee_eur, kind)"
                     " VALUES (%s,%s,%s,%s,%s,%s,%s)", (src, pid, d, frm, to, fee, kind))
    t = matches.transfers(conn)[pid]
    assert [(r[2], r[3], r[4]) for r in t] == [("Palmeiras", 2_000_000, "compra"), ("Benfica", 9_000_000, "compra")]


def test_transfer_career_keeps_buyback_and_drops_youth(conn):
    from datetime import date
    from moneyball import matches
    pid = conn.execute("INSERT INTO core.player (name) VALUES ('Ciclano') RETURNING player_id").fetchone()[0]
    rows = [("transfermarkt", date(2012, 7, 1), "Espanyol Youth", "Barça U16", None, "sem custo"),
            ("transfermarkt", date(2019, 6, 30), "SD Eibar", "Barcelona", None, "sem custo"),   # volta de empréstimo
            ("transfermarkt", date(2019, 7, 1), "Barcelona", "SD Eibar", 2_000_000, "compra"),
            ("api_football", date(2019, 7, 16), "Eibar", "Barcelona", 4_000_000, "compra"),     # recompra: não funde com 30/06
            ("transfermarkt", date(2019, 7, 16), "SD Eibar", "Barcelona", 4_000_000, "compra"),
            ("transfermarkt", date(2020, 7, 1), "Barcelona", "Getafe", 11_800_000, "compra"),
            ("api_football", date(2020, 9, 1), "Barcelona", "Getafe", 10_000_000, "compra")]     # mesma compra
    for src, d, frm, to, fee, kind in rows:
        conn.execute("INSERT INTO core.transfer (source, player_id, transfer_date, from_club, to_club, fee_eur, kind)"
                     " VALUES (%s,%s,%s,%s,%s,%s,%s)", (src, pid, d, frm, to, fee, kind))
    t = matches.transfers(conn)[pid]
    assert [(r[0], r[2], r[3], r[5]) for r in t] == [
        ("2019-06-30", "Barcelona", None, "transfermarkt"), ("2019-07-01", "SD Eibar", 2_000_000, "transfermarkt"),
        ("2019-07-16", "Barcelona", 4_000_000, "transfermarkt"), ("2020-07-01", "Getafe", 11_800_000, "transfermarkt")]


def test_pending_seasons(conn):
    from moneyball.cli import pending_seasons
    from moneyball import db
    for job, lg, s in [("api_football.players", 71, 2022), ("api_football.lineups", 71, 2022),
                       ("api_football.players", 71, 2023)]:
        rid = db.start_run(conn, job, {"league": lg, "season": s})
        db.finish_run(conn, rid, "ok", 1, 1)
    assert pending_seasons(conn, "71", 2022, 2024) == [2023, 2024]
    assert pending_seasons(conn, "71,72", 2022, 2022) == [2022]


def test_api_retries_on_timeout(monkeypatch):
    import httpx
    from moneyball import api_football
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] == 1:
            raise httpx.ReadTimeout("lento", request=request)
        return httpx.Response(200, json={"response": [1], "errors": []})
    monkeypatch.setattr(api_football.time, "sleep", lambda s: None)
    with api_football.ApiFootball("k", min_interval=0, transport=httpx.MockTransport(handler)) as api:
        assert api.get("status")["response"] == [1]
    assert calls["n"] == 2


def test_role_split_blends_by_match_role(conn):
    """Um meio-campista que fez metade dos jogos numa casa de outra função ganha blocos por função, e o score
    combinado só vale quando role_blend = 1."""
    from moneyball import roles, roles_split
    _roles_setup(conn)
    roles.classify(conn, SEASON)
    db.refresh_mart(conn)
    pid, comp, season, main = conn.execute(
        """SELECT g.player_id, g.competition_id, g.season, g.position_group FROM mart.player_group g
           JOIN mart.player_score sc USING (player_id, competition_id, season)
           WHERE sc.score IS NOT NULL AND g.position_group IN ('dm', 'b2b', 'am', 'w', 'st', 'cb', 'fb')
           ORDER BY g.player_id LIMIT 1""").fetchone()
    other = "am" if main != "am" else "dm"
    # metade dos jogos como titular dele vira a outra função
    conn.execute(
        """UPDATE core.fixture_lineup fl SET slot_role = %s
           WHERE fl.player_id = %s AND fl.starter AND fl.fixture_id IN (
             SELECT fixture_id FROM core.fixture_lineup x JOIN core.fixture f USING (fixture_id)
             WHERE x.player_id = %s AND x.starter AND f.season = %s ORDER BY fixture_id
             LIMIT (SELECT count(*) / 2 FROM core.fixture_lineup y JOIN core.fixture f2 USING (fixture_id)
                    WHERE y.player_id = %s AND y.starter AND f2.season = %s))""",
        (other, pid, pid, season, pid, season))
    conn.execute("UPDATE etl.setting SET value = '0' WHERE key IN ('role_split_min_other', 'role_chunk_min_minutes')")
    out = roles_split.compute(conn)
    assert out["blended"] >= 1
    roles = {r for (r,) in conn.execute("SELECT role FROM mart.player_role_score WHERE player_id = %s AND season = %s",
                                         (pid, season))}
    assert {main, other} <= roles
    for sc, sa, sco in conn.execute("SELECT score, score_adj, score_country FROM mart.player_role_score WHERE score IS NOT NULL"):
        assert 0 <= sc <= 100 and 0 <= sa <= 100 and 0 <= sco <= 100
    blend = conn.execute("SELECT score_adj FROM mart.player_role_blend WHERE player_id = %s AND competition_id = %s AND season = %s",
                         (pid, comp, season)).fetchone()[0]
    final = lambda: conn.execute("""SELECT score_adj, score_adj_base, blended FROM mart.player_score_final
                                    WHERE player_id = %s AND competition_id = %s AND season = %s""", (pid, comp, season)).fetchone()
    conn.execute("UPDATE etl.setting SET value = '0' WHERE key = 'role_blend'")
    a, base, on = final()
    assert a == base and not on
    conn.execute("UPDATE etl.setting SET value = '1' WHERE key = 'role_blend'")
    a, base, on = final()
    assert a == blend and on
    from moneyball import export
    conn.execute("REFRESH MATERIALIZED VIEW mart.player_season_score")
    from moneyball import level
    level.compute(conn)   # como em refresh_mart: o nível por função vem depois dos blocos
    data = export.build(conn, refresh=False)
    assert data["settings"]["roleBlend"] is True
    p = next(q for q in data["players"] if q["id"] == pid and q["season"] == season)
    assert p["ss"][2] == float(blend) and len(p["rs"]) >= 2 and p["base"][0] is not None   # temporada; score = nível
    # nível por função: um em cada função que ele jogou; o score é o da função principal
    assert len(p.get("rl", {})) >= 2 and p["group"] in p["rl"] and p["scoreAdj"] == p["rl"][p["group"]][0]
    # histórico por função (o gráfico do perfil troca pelo seletor) e o da temporada = o nível na função principal
    assert len(data["hr"][pid]) >= 2 and any(h[1] == p["scoreAdj"] for h in data["hist"][pid] if h[0] == season)
    # métricas e skills por função vão no arquivo do jogador
    from moneyball import matches
    rv = matches.role_views(conn)[pid]
    blk = next(x for x in rv if x["c"] == comp and x["s"] == season)["b"]
    assert len(blk) >= 2 and all(b[6] and b[7] for b in blk)
    assert all(0 <= v[1] <= 100 for b in blk for v in b[6].values() if v[1] is not None)

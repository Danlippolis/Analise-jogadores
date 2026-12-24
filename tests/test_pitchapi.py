"""PitchAPI: cliente (envelope, novas tentativas, teto), casamento de ligas, partidas e jogadores, e a carga até o
mart com uma PitchAPI falsa montada a partir das partidas do banco de teste."""
import json
import os
import random

import httpx
import pytest

from moneyball import pitchapi as pa
from moneyball.market import words


def test_season_of():
    assert pa.season_of("2026") == 2026
    assert pa.season_of("2025/2026") == 2025
    assert pa.season_of("2024/25") == 2024
    assert pa.season_of("x") is None


def test_pick_league():
    leagues = [
        {"id": "l_it", "name": "Serie A", "country_code": "IT"},
        {"id": "l_brw", "name": "Brasileirão Feminino Série A1", "country_code": "BR"},
        {"id": "l_br", "name": "Brasileirão Série A", "country_code": "BR"},
        {"id": "l_brb", "name": "Brasileirão Série B", "country_code": "BR"},
        {"id": "l_es", "name": "LaLiga", "country_code": "ES"},
        {"id": "l_en", "name": "Premier League", "country_code": "GB-ENG"},
        {"id": "l_fr", "name": "Ligue 1", "country_code": "FR"},
        {"id": "l_frc", "name": "Coupe de France", "country_code": "FR"},
    ]
    assert pa.pick_league("Serie A", "Brazil", leagues)["id"] == "l_br"
    assert pa.pick_league("Serie B", "Brazil", leagues)["id"] == "l_brb"
    assert pa.pick_league("Serie A", "Italy", leagues)["id"] == "l_it"
    assert pa.pick_league("La Liga", "Spain", leagues)["id"] == "l_es"
    assert pa.pick_league("Premier League", "England", leagues)["id"] == "l_en"
    assert pa.pick_league("Ligue 1", "France", leagues)["id"] == "l_fr"
    assert pa.pick_league("Bundesliga", "Germany", leagues) is None


def test_match_fixtures_by_date_score_names_then_teams():
    from datetime import date
    ours = [  # (fixture, dia, mandante_id, mandante, visitante_id, visitante, gols)
        (1, date(2026, 5, 3), 10, "Palmeiras", 20, "Atletico-MG", 2, 1),
        (2, date(2026, 5, 3), 30, "Flamengo", 40, "Gremio", 0, 0),
        (3, date(2026, 5, 10), 20, "Atletico-MG", 10, "Palmeiras", 1, 1),
        (4, date(2026, 5, 17), 10, "Palmeiras", 40, "Gremio", None, None),
        (5, date(2026, 5, 24), 40, "Gremio", 20, "Atletico-MG", 3, 0),
    ]
    pitch = [
        {"id": "m1", "date": "2026-05-04", "home_team": {"id": "t_pal", "name": "SE Palmeiras"},
         "away_team": {"id": "t_cam", "name": "Atlético Mineiro"}, "score_home": 2, "score_away": 1},
        {"id": "m2", "date": "2026-05-03", "home_team": {"id": "t_fla", "name": "CR Flamengo"},
         "away_team": {"id": "t_gre", "name": "Grêmio"}, "score_home": 0, "score_away": 0},
        {"id": "m3", "date": "2026-05-10", "home_team": {"id": "t_cam", "name": "Atlético Mineiro"},
         "away_team": {"id": "t_pal", "name": "SE Palmeiras"}, "score_home": 1, "score_away": 1},
        # data diferente (adiada) e sem placar: casa pelos times já casados (±3 dias)
        {"id": "m4", "date": "2026-05-19", "home_team": {"id": "t_pal", "name": "SE Palmeiras"},
         "away_team": {"id": "t_gre", "name": "Grêmio"}},
        {"id": "m9", "date": "2026-08-01", "home_team": {"id": "t_x", "name": "Outro"},
         "away_team": {"id": "t_y", "name": "Time"}, "score_home": 1, "score_away": 0},
    ]
    got = pa.match_fixtures(pitch, ours, {"t_gre": 40})
    assert got == {"m1": 1, "m2": 2, "m3": 3, "m4": 4}


def test_match_players_names_known_and_elimination():
    ours = [(1, words("R. Veiga") | words("Raphael") | words("Veiga"), 90),
            (2, words("Gabriel Barbosa") | words("Gabriel") | words("Barbosa Almeida"), 64),
            (3, words("Weverton") | words("Weverton") | words("Pereira da Silva"), 90),
            (4, words("Marcos Rocha") | words("Marcos") | words("Rocha"), 0)]
    theirs = [{"id": "p_v", "name": "Raphael Veiga", "minutes": 90},
              {"id": "p_g", "name": "Gabigol", "minutes": 64},          # apelido: só por eliminação
              {"id": "p_w", "name": "Weverton", "minutes": 90}]
    got = pa.match_players(theirs, ours, {"p_w": 3})
    assert got == {"p_v": (1, True), "p_w": (3, True), "p_g": (2, False)}
    # dois nossos com o mesmo nome e minutos: nenhum vínculo
    twins = [(7, words("Lucas Silva"), 90), (8, words("Lucas Silva"), 90)]
    assert pa.match_players([{"id": "p_l", "name": "Lucas Silva", "minutes": 45}], twins, {}) == {}


def test_advanced_row_keeps_missing_as_null():
    r = pa.advanced_row({"minutes_played": 77, "passing": {"progressive_passes": 6, "passes_into_box": 2},
                         "creation": {"sca": 3, "xag": 0.21, "xg_buildup": None},
                         "possession_value": {"xt_total": 0.12}, "defending": {"aerials": 4, "aerials_won": 3}})
    assert r["minutes"] == 77 and r["prog_passes"] == 6 and r["sca"] == 3 and r["xag"] == 0.21
    assert r["xg_buildup"] is None and r["vaep"] is None and r["xt"] == 0.12 and r["aerials_won"] == 3


def _client(handler, **kw):
    return pa.PitchApi("pk_test_x", min_interval=0, transport=httpx.MockTransport(handler), **kw)


def test_client_envelope_retry_and_budget(monkeypatch):
    monkeypatch.setattr(pa.time, "sleep", lambda s: None)
    calls = []

    def handler(req):
        calls.append(req)
        if len(calls) == 1:
            return httpx.Response(429, headers={"Retry-After": "1"}, json={"error": {"code": "RATE_LIMIT_EXCEEDED"}})
        if req.url.path.endswith("/advanced/players"):
            return httpx.Response(404, json={"error": {"code": "ANALYTICS_UNAVAILABLE", "message": "no analytics"}})
        return httpx.Response(200, json={"data": {"leagues": []}})

    api = _client(handler, max_requests=3)
    assert api.get("/leagues") == {"leagues": []}
    assert calls[-1].headers["X-API-KEY"] == "pk_test_x" and len(calls) == 2
    with pytest.raises(pa.PitchError) as e:
        api.get("/matches/m_1/advanced/players")
    assert e.value.code == "ANALYTICS_UNAVAILABLE" and e.value.status == 404
    with pytest.raises(pa.Budget):
        api.get("/leagues")


# ---------------------------------------------------------------- ponta a ponta no Postgres

URL = os.environ.get("TEST_DATABASE_URL")


@pytest.fixture()
def conn():
    if not URL:
        pytest.skip("defina TEST_DATABASE_URL para rodar")
    from moneyball import db
    with db.connect(URL) as c:
        with c.transaction():
            c.execute("DROP SCHEMA IF EXISTS mart, etl, core, raw CASCADE; DROP TABLE IF EXISTS public.schema_migration")
        db.migrate(c)
        yield c


class FakePitch:
    """PitchAPI montada do banco: uma liga com as partidas jogadas e, em cada uma, os jogadores com minutos."""

    def __init__(self, conn, season):
        self.season = season
        comp = conn.execute("SELECT name FROM core.competition LIMIT 1").fetchone()[0]
        self.leagues = [{"id": "l_main", "name": "Brasileirão " + comp, "country_code": "BR", "is_free": True,
                         "seasons": [str(season), str(season - 1)]},
                        {"id": "l_w", "name": "Brasileirão Feminino " + comp, "country_code": "BR", "is_free": True,
                         "seasons": [str(season)]}]
        self.matches = []
        self.players = {}
        rnd = random.Random(3)
        rows = conn.execute(
            """SELECT f.fixture_id, (f.kickoff AT TIME ZONE 'UTC')::date, f.home_team_id, th.name, f.away_team_id,
                      ta.name, f.home_goals, f.away_goals
               FROM core.fixture f JOIN core.team th ON th.team_id = f.home_team_id
               JOIN core.team ta ON ta.team_id = f.away_team_id
               WHERE f.home_goals IS NOT NULL ORDER BY f.fixture_id""").fetchall()
        for fid, d, hid, hn, aid, an, hg, ag in rows:
            mid = f"m_{fid}"
            self.matches.append({"id": mid, "date": d.isoformat(), "status": "finished",
                                 "home_team": {"id": f"t_{hid}", "name": hn + " FC"},
                                 "away_team": {"id": f"t_{aid}", "name": an}, "score_home": hg, "score_away": ag})
            lines = []
            for pid, tid, mins, name in conn.execute(
                    """SELECT ms.player_id, ms.team_id, ms.minutes, p.name FROM core.player_match_stats ms
                       JOIN core.player p USING (player_id) WHERE ms.fixture_id = %s AND ms.minutes > 0""", (fid,)):
                lines.append({"player": {"id": f"p_{pid}", "name": name}, "team_id": f"t_{tid}", "minutes_played": mins,
                              "actions": 40, "passing": {"progressive_passes": rnd.randint(0, 9), "passes_into_box": rnd.randint(0, 3)},
                              "carrying": {"progressive_carries": rnd.randint(0, 6), "carries_into_final_third": rnd.randint(0, 4)},
                              "creation": {"sca": rnd.randint(0, 5), "xag": round(rnd.random() * 0.4, 3), "xg_buildup": 0.1},
                              "defending": {"clearances": rnd.randint(0, 5), "aerials": 4, "aerials_won": rnd.randint(0, 4)},
                              "possession_value": {"xt_total": round(rnd.random() * 0.3, 3)}})
            self.players[mid] = lines
        self.calls = []

    def __call__(self, req):
        path = req.url.path.removeprefix("/v1")
        self.calls.append(path)
        if path == "/leagues":
            return httpx.Response(200, json={"data": {"leagues": self.leagues}})
        if path == "/leagues/l_main/matches":
            if req.url.params.get("season") != str(self.season):
                return httpx.Response(403, json={"error": {"code": "PLAN_UPGRADE_REQUIRED", "message": "pro"}})
            return httpx.Response(200, json={"data": {"league": {"id": "l_main", "season": str(self.season)},
                                                      "matches": self.matches}})
        if path.endswith("/advanced/players"):
            mid = path.split("/")[2]
            if mid == self.matches[0]["id"]:
                return httpx.Response(404, json={"error": {"code": "ANALYTICS_UNAVAILABLE", "message": "x"}})
            return httpx.Response(200, json={"data": {"match_id": mid, "sorted_by": "actions", "players": self.players[mid]}})
        return httpx.Response(404, json={"error": {"code": "RESOURCE_NOT_FOUND", "message": path}})


def test_sync_end_to_end(conn, tmp_path):
    from moneyball import db, export
    from test_pipeline_pg import _roles_setup
    from fake_api import SEASON
    _roles_setup(conn)
    with conn.transaction():   # nomes de verdade: "Time A/B/C" ficam iguais sem as letras soltas
        for old, name in (("Time A", "Palmeiras"), ("Time B", "Flamengo"), ("Time C", "Corinthians")):
            conn.execute("UPDATE core.team SET name = %s WHERE name = %s", (name, old))
        # "Jogador 12" vira só "jogador" sem os números: nomes distintos para o casamento
        conn.execute("""UPDATE core.player SET name = 'Joao ' || translate(player_id::text, '0123456789', 'abcdefghij') || 'x',
                                               first_name = NULL, last_name = NULL""")
        # uma partida da temporada anterior: a PitchAPI grátis não dá ('plan')
        conn.execute("""INSERT INTO core.fixture (fixture_id, competition_id, season, kickoff, home_team_id, away_team_id, status)
                        SELECT 999999, competition_id, season - 1, kickoff - interval '1 year', home_team_id, away_team_id, 'NS'
                        FROM core.fixture LIMIT 1""")
    fake = FakePitch(conn, SEASON)
    with pa.PitchApi("pk_test_x", min_interval=0, transport=httpx.MockTransport(fake)) as api:
        res = pa.sync(conn, api)
    n = len(fake.matches)
    assert res["leagues"] == 1 and res["linked"] == n and res["plan"] == 1
    adv = res["advanced"]
    assert adv["fetched"] == n - 1 and adv["unavailable"] == 1 and adv["unmatched"] == 0
    assert conn.execute("SELECT count(*) FROM core.player_match_advanced").fetchone()[0] == \
        sum(len(v) for k, v in fake.players.items() if k != fake.matches[0]["id"])
    links = conn.execute("""SELECT count(*), count(*) FILTER (WHERE external_id = 'p_' || internal_id)
                            FROM core.external_id WHERE source = 'pitchapi' AND entity = 'player'""").fetchone()
    assert links[0] > 0 and links[0] == links[1]
    db.refresh_mart(conn)
    pm = conn.execute("""SELECT count(*), count(percentile) FROM mart.player_metric WHERE metric = 'prog_passes90'""").fetchone()
    assert pm[0] > 0 and pm[1] > 0
    # minutos da puxada = só os jogos cobertos (o 1º ficou sem análise)
    row = conn.execute("""SELECT pm.value, a.prog_passes * 90.0 / a.adv_minutes FROM mart.player_metric pm
                          JOIN mart.player_advanced a USING (player_id, competition_id, season)
                          WHERE pm.metric = 'prog_passes90' LIMIT 1""").fetchone()
    assert abs(row[0] - float(row[1])) < 1e-9
    # a rodada seguinte: temporada encerrada 'plan' não é pedida de novo; a atual sim; nada a buscar de análise
    fake.calls.clear()
    with pa.PitchApi("pk_test_x", min_interval=0, transport=httpx.MockTransport(fake)) as api:
        res2 = pa.sync(conn, api)
    assert res2["advanced"]["fetched"] == 0 and fake.calls.count("/leagues/l_main/matches") == 1
    assert conn.execute("SELECT status FROM core.pitch_league_season WHERE season_ext = %s",
                        (str(SEASON - 1),)).fetchone()[0] == "plan"
    out = tmp_path / "data.json"
    export.write(conn, out)
    data = json.loads(out.read_text())
    assert "prog_passes90" in [m["key"] for m in data["metrics"]]

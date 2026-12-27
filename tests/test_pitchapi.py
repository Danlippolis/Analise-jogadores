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
    cup = [*leagues, {"id": "l_cdb", "name": "Copa do Brasil", "country_code": "BRA"},
           {"id": "l_cdbw", "name": "Copa do Brasil Women", "country_code": "BRA"}]
    assert pa.pick_league("Copa Do Brasil", "Brazil", leagues, cup=True) is None     # hoje a PitchAPI não tem
    assert pa.pick_league("Copa Do Brasil", "Brazil", cup, cup=True)["id"] == "l_cdb"
    assert pa.pick_league("Copa Do Brasil", "Brazil", cup) is None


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


def test_detail_row_reads_groups_in_both_shapes():
    grp = {"stats": {"Rótulo": {"key": "dribbled_past", "stat": {"type": "integer", "value": 0}},
                     "Sem valor": {"key": "owngoal", "stat": None}}}
    assert pa.detail_row([grp]) == pa.detail_row(grp) == {"dribbled_past": 0}
    assert pa.detail_row(None) == {}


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


def test_client_stops_when_the_daily_quota_is_over(monkeypatch):
    """Cota do dia: a espera pedida é de horas. Para na hora e não gasta a rodada insistindo partida a partida."""
    slept, calls = [], []
    monkeypatch.setattr(pa.time, "sleep", slept.append)

    def handler(req):
        calls.append(req)
        return httpx.Response(429, headers={"Retry-After": "26319"}, json={"error": {"code": "DAILY_QUOTA_EXCEEDED"}})

    api = _client(handler)
    for _ in range(3):
        with pytest.raises(pa.Budget):
            api.get("/matches/m_1/players")
    assert len(calls) == 1 and api.requests_used == 1 and not [s for s in slept if s > 1]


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
        self.players, self.shots, self.team_adv = {}, {}, {}
        self.block_shots = False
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
                              "carrying": {"progressive_carries": rnd.randint(0, 6), "carries_into_final_third": rnd.randint(0, 4),
                                           "miscontrols": rnd.randint(0, 3), "dispossessed": rnd.randint(0, 2)},
                              "creation": {"sca": 5, "sca_breakdown": {"pass_dead": rnd.randint(0, 2)},
                                           "xag": round(rnd.random() * 0.4, 3), "xg_buildup": 0.1},
                              "defending": {"clearances": rnd.randint(0, 5), "aerials": 4, "aerials_won": rnd.randint(0, 4)},
                              "possession_value": {"xt_total": round(rnd.random() * 0.3, 3), "vaep_offensive": 0.2,
                                                   "vaep_defensive": round(rnd.random() * 0.1 - 0.05, 3)}})
            self.players[mid] = lines
            # finalizações: um chute de cada jogador (o 1º de cada time é o "goleiro" do outro); um pênalti convertido
            sides = {}
            for ln in lines:
                sides.setdefault(ln["team_id"], []).append(ln["player"])
            shots = []
            for i, ln in enumerate(lines):
                other = [t for t in sides if t != ln["team_id"]]
                keeper = sides[other[0]][0] if other else None
                shots.append({"id": f"s_{fid}_{i}", "player": ln["player"], "team_id": ln["team_id"], "x": 90, "y": 50,
                              "expected_goals": 0.1, "expected_goals_on_target": 0.3 if i % 2 else None,
                              "is_on_target": bool(i % 2), "is_inside_box": True, "shot_type": "save" if i % 2 else "miss",
                              "situation": "assisted", "minute": 10 + i, "event_type": "shot", "keeper": keeper})
            if shots:
                shots[0].update({"situation": "penalty", "event_type": "goal", "expected_goals": 0.79, "is_on_target": True,
                                 "expected_goals_on_target": 0.9})
            self.shots[mid] = shots
            self.team_adv[mid] = [{"team": {"id": f"t_{t}", "name": "x"}, "territory": {"possession_pct": 55.0, "field_tilt": 60.0,
                                                                               "box_entries": 12},
                                  "defending": {"ppda": 9.5, "high_turnovers": 4}, "tempo": {"direct_speed": 1.2}}
                                 for t in (hid, aid)]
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
        if path.endswith("/shots"):
            if self.block_shots:
                return httpx.Response(403, json={"error": {"code": "PLAN_UPGRADE_REQUIRED", "message": "pro"}})
            mid = path.split("/")[2]
            return httpx.Response(200, json={"data": {"match_id": mid, "periods": [{"period": "ALL", "shots": self.shots[mid]}]}})
        if path.endswith("/advanced") and path.count("/") == 3:
            mid = path.split("/")[2]
            return httpx.Response(200, json={"data": {"match_id": mid, "teams": self.team_adv[mid]}})
        if path == "/exports/datasets":
            return httpx.Response(200, json={"data": {"datasets": [{"name": "player_match", "description": "x", "columns": ["a"]}],
                                                      "formats": ["csv"]}})
        if path.endswith("/advanced/players"):
            mid = path.split("/")[2]
            if mid == self.matches[0]["id"]:
                return httpx.Response(404, json={"error": {"code": "ANALYTICS_UNAVAILABLE", "message": "x"}})
            return httpx.Response(200, json={"data": {"match_id": mid, "sorted_by": "actions", "players": self.players[mid]}})
        if path.endswith("/players") and path.count("/") == 3:
            mid = path.split("/")[2]
            return httpx.Response(200, json={"data": self.detail(mid)})
        return httpx.Response(404, json={"error": {"code": "RESOURCE_NOT_FOUND", "message": path}})

    def detail(self, mid):
        """Linha de estatísticas: o 1º jogador erra num gol e faz um pênalti; a 2ª partida não tem o detalhe (Série B)."""
        st = lambda k, v: {"key": k, "stat": {"type": "integer", "value": v}}  # noqa: E731
        out = []
        for i, ln in enumerate(self.players[mid]):
            top = {"Minutes played": st("minutes_played", ln["minutes_played"])}
            if i == 0:
                top.update({"Error led to goal": st("errors_led_to_goal", 1), "Penalty conceded": st("conceded_penalties", 1)})
            defense = {} if mid == self.matches[1]["id"] else {"Dribbled past": st("dribbled_past", i % 3), "Touches in opposition box": st("touches_opp_box", i),
                                                                  **({"Offsides": st("Offsides", 2)} if i == 1 else {})}
            out.append({"player": ln["player"], "team_id": ln["team_id"],
                        "stats": [{"key": "top_stats", "stats": top if defense else {}}, {"key": "defense", "stats": defense}]})
        return out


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
    # finalizações e estatística de time: só das partidas com análise por jogador
    assert res["shots"]["fetched"] == n - 1 and res["team"]["fetched"] == n - 1 and res["advanced_v2"]["fetched"] == 0
    assert res["shots_linked_pct"] == 100
    shots = conn.execute("""SELECT count(*), count(*) FILTER (WHERE penalty AND goal), count(keeper_id)
                            FROM core.match_shot""").fetchone()
    assert shots[0] == sum(len(v) for k, v in fake.shots.items() if k != fake.matches[0]["id"]) and shots[1] == sum(1 for k, v in fake.shots.items() if v and k != fake.matches[0]["id"])
    assert shots[2] == shots[0]
    assert conn.execute("SELECT count(*) FROM core.team_match_advanced").fetchone()[0] == 2 * (n - 1)
    assert conn.execute("SELECT value FROM etl.setting WHERE key = 'pitchapi_exports'").fetchone()[0].startswith('{"datasets"')
    # estatística detalhada: a partida sem ela não vira zero; a resposta não vai para o raw
    full = [v for k, v in fake.players.items() if v and k not in (fake.matches[0]["id"], fake.matches[1]["id"])]
    assert res["detail"]["fetched"] == n - 1 and res["faults"][0]["partidas"] == len(full)
    assert conn.execute("SELECT count(*) FROM core.player_match_detail").fetchone()[0] == \
        sum(len(v) for v in full)
    assert conn.execute("SELECT sum(errors_goal), sum(pens_conceded), sum(own_goals) FROM core.player_match_detail").fetchone() == \
        (len(full), len(full), 0)
    assert conn.execute("SELECT count(*) FROM raw.api_response WHERE endpoint = 'detail'").fetchone()[0] == 0
    # campo que a partida traz: ausente é zero (impedimentos); que ela não traz: NULL (bolas longas)
    assert conn.execute("""SELECT sum(offsides), count(offsides) = count(*), max(touches_box) > 0, count(long_balls)
                           FROM core.player_match_detail""").fetchone() == (2 * len(full), True, True, 0)
    db.refresh_mart(conn)
    row = conn.execute("""SELECT pm.value, d.dribbled_past * 90.0 / d.minutes FROM mart.player_metric pm
                          JOIN mart.player_detail d USING (player_id, competition_id, season)
                          WHERE pm.metric = 'dribbled_past90' AND d.dribbled_past > 0 LIMIT 1""").fetchone()
    assert abs(row[0] - float(row[1])) < 1e-9
    for metric in ("dribbled_past90", "npxg90", "sca_open90", "losses90", "goals_xg90", "gk_prevented90", "vaep_def90"):
        assert conn.execute("SELECT count(percentile) FROM mart.player_metric WHERE metric = %s", (metric,)).fetchone()[0] > 0, metric
    # npxG sem o pênalti; xG por finalização com o mesmo denominador; gols acima do xG pode ser negativo, sem ajuste de nível
    row = conn.execute("""SELECT pm.value, s.npxg * 90.0 / s.shot_minutes FROM mart.player_metric pm
                          JOIN mart.player_shooting s USING (player_id, competition_id, season)
                          WHERE pm.metric = 'npxg90' LIMIT 1""").fetchone()
    assert abs(float(row[0]) - float(row[1])) < 1e-9
    assert conn.execute("""SELECT bool_and(value_adj = value) FROM mart.player_metric_adj WHERE metric = 'goals_xg90'""").fetchone()[0]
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
    assert res2["shots"]["fetched"] == 0 and res2["team"]["fetched"] == 0
    assert res2["detail"]["fetched"] == 0
    assert "/exports/datasets" not in fake.calls
    assert conn.execute("SELECT status FROM core.pitch_league_season WHERE season_ext = %s",
                        (str(SEASON - 1),)).fetchone()[0] == "plan"
    # análise baixada antes da segunda leva: baixa de novo; finalizações fora do plano: param e ficam marcadas
    with conn.transaction():
        conn.execute("UPDATE core.pitch_match SET adv_version = 1, shots_status = NULL WHERE adv_status = 'ok'")
    fake.calls.clear()
    fake.block_shots = True
    with pa.PitchApi("pk_test_x", min_interval=0, transport=httpx.MockTransport(fake)) as api:
        res3 = pa.sync(conn, api)
    assert res3["advanced_v2"]["fetched"] == n - 1 and res3["shots"]["blocked_since"]
    assert sum(1 for c in fake.calls if c.endswith("/shots")) == pa.PLAN_STOP
    fake.calls.clear()
    with pa.PitchApi("pk_test_x", min_interval=0, transport=httpx.MockTransport(fake)) as api:
        res4 = pa.sync(conn, api)
    assert "blocked_since" in res4["shots"] and not any(c.endswith("/shots") for c in fake.calls)
    out = tmp_path / "data.json"
    export.write(conn, out)
    data = json.loads(out.read_text())
    assert "prog_passes90" in [m["key"] for m in data["metrics"]] and "npxg90" in [m["key"] for m in data["metrics"]]
    assert any(v[3] for v in data["teamStyle"].values())
    assert sum(p["flt"][2] for p in data["players"] if p.get("flt")) == len(full)
    # característica de jogo chega à página (a base falsa é pequena demais para ter alguma: entra à mão, sem recalcular)
    who = conn.execute("SELECT player_id, competition_id, season FROM mart.player_season LIMIT 1").fetchone()
    conn.execute("""INSERT INTO mart.player_trait VALUES (%s, %s, %s, 'criativo', 83.6, '[]'), (%s, %s, %s, 'passador', 91.2, '[]'),
                    (%s, %s, %s, 'f_drible', 88.0, '[]')""", who * 3)
    page = export.pack(export.build(conn, refresh=False))
    assert [p["tr"] for p in page["players"] if (p["id"], p["comp"], p["season"]) == who] == [[["passador", 91], ["criativo", 84]]]
    assert [p["wk"] for p in page["players"] if p.get("wk")] == [[["f_drible", 88]]]
    assert data["traits"]["passador"] == "Passador" and data["traits"]["f_drible"] == "Erra muitos dribles"
    # nível: o score passa a ser o nível (level.py); a temporada fica em ss
    assert conn.execute("SELECT count(*) FROM mart.player_level").fetchone()[0] > 0
    with_ss = [p for p in data["players"] if p.get("ss")]
    assert with_ss and all(p.get("lv") for p in with_ss)

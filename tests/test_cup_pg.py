"""Copa nacional: carga, isolamento das réguas e efeito no nível. Precisa de TEST_DATABASE_URL (veja test_pipeline_pg)."""
import json
import math

import pytest

from moneyball import blocks, cup, db, level, matches, roles
from moneyball.pipeline import cup_seasons, ingest_cups, ingest_lineups, ingest_players, sync_api_transfers

from fake_api import SEASON, FakeApi, players_items
from test_pipeline_pg import conn, count, pytestmark  # noqa: F401

A = [(1001, "Time A"), (1002, "Time B"), (1003, "Time C")]
B = [(2001, "B1"), (2002, "B2"), (2003, "B3")]
CUP = [A[0], B[0], (3001, "Time sem liga")]
# colunas de quando rodou; o resto do mart tem que ficar igual
CLOCK = {"computed_at", "calibrated_at", "updated_at"}


def cup_api(season=SEASON):
    pick = lambda items, team: [i for i in items if i["statistics"][0]["team"]["id"] == team[0]]
    items = (pick(players_items(season=season), A[0]) + pick(players_items(league=72, id_offset=1000, teams=B, season=season), B[0])
             + pick(players_items(id_offset=5000, teams=CUP, season=season), CUP[2]))
    return FakeApi(items, league=73, teams=CUP, season=season)


@pytest.fixture()
def leagues(conn):  # noqa: F811
    for season in (2025, SEASON):
        for lg, off, teams in ((71, 0, A), (72, 1000, B)):
            api = FakeApi(players_items(league=lg, id_offset=off, teams=teams, season=season, seed=season), league=lg, teams=teams, season=season)
            ingest_players(conn, api, lg, season, refresh=False)
            ingest_lineups(conn, api, lg, season)
    recalc(conn)
    return conn


def recalc(conn):  # noqa: F811
    for season in (2025, SEASON):
        roles.classify(conn, season)
    db.refresh_mart(conn)


def load_cup(conn):  # noqa: F811
    for season in (2025, SEASON):
        assert ingest_lineups(conn, cup_api(season), 73, season)["status"] == "ok"


def snapshot(conn):  # noqa: F811
    """Todo o mart e a função dos jogadores, sem as linhas da própria copa."""
    cup_id = conn.execute("SELECT competition_id FROM core.competition WHERE kind = 'Cup'").fetchone()
    rels = conn.execute(
        """SELECT n.nspname || '.' || c.relname, array_agg(a.attname::text ORDER BY a.attnum)
           FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
           JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
           WHERE (n.nspname = 'mart' AND c.relkind IN ('r', 'm', 'v')) OR (n.nspname, c.relname) = ('core', 'player_role_auto')
           GROUP BY 1""").fetchall()
    out = {}
    for rel, cols in rels:
        keep = [c for c in cols if c not in CLOCK]
        where = f"WHERE competition_id <> {cup_id[0]}" if cup_id and "competition_id" in cols else ""
        out[rel] = sorted(repr(r) for r in conn.execute(f"SELECT {', '.join(keep)} FROM {rel} {where}"))
    return out


def test_cup_with_weight_zero_changes_nothing(leagues, monkeypatch):
    monkeypatch.setattr(cup, "GAP_MIN", 1)
    conn = leagues  # noqa: F811
    recalc(conn)                                            # a primeira passada mede nível e pesos; a segunda é estável
    before = snapshot(conn)
    load_cup(conn)
    assert count(conn, "SELECT count(*) FROM core.fixture JOIN core.competition USING (competition_id) WHERE kind = 'Cup'") == 24
    conn.execute("UPDATE etl.setting SET value = '0' WHERE key = 'cup_weight_fixed'")
    recalc(conn)
    after = snapshot(conn)
    assert len(before["mart.player_level"]) > 50 and before.keys() == after.keys()
    ignore = {"mart.predictive_check"}                      # o resumo do nível passa a contar o que mediu da copa
    assert [r for r in before if before[r] != after[r] and r not in ignore] == []


def test_cup_moves_only_who_played_it(leagues, monkeypatch):
    monkeypatch.setattr(cup, "GAP_MIN", 1)
    conn = leagues  # noqa: F811
    conn.execute("UPDATE etl.setting SET value = '1' WHERE key = 'cup_weight_fixed'")
    recalc(conn)
    before = snapshot(conn)
    levels = lambda: {(p, s, r): (lv, n, m, e) for p, s, r, lv, n, m, e in conn.execute(
        "SELECT player_id, season, role, level, cup_matches, cup_minutes, cup_effect FROM mart.player_level")}
    old = levels()
    load_cup(conn)
    recalc(conn)
    new, after = levels(), snapshot(conn)
    moved = {k for k in new if new[k][2] > 0}
    assert moved and old.keys() == new.keys()
    assert all(new[k][0] == old[k][0] and new[k][3] == 0 for k in new if k not in moved)
    assert all(math.isclose(new[k][0] - old[k][0], new[k][3], abs_tol=2e-3) for k in moved)
    assert any(abs(new[k][3]) > 1e-3 for k in moved)
    clubs = {t for (t,) in conn.execute(
        """SELECT DISTINCT t.name FROM mart.player_level l JOIN core.player_season_stats s USING (player_id, competition_id, season)
           JOIN core.team t USING (team_id) WHERE l.cup_minutes > 0""")}
    assert {"Time A", "B1"} <= clubs                        # os dois lados do confronto entre ligas
    # ranking e temporada intocados
    for rel in ("mart.player_card", "mart.player_season_score", "mart.player_role_score", "mart.profile_weight", "core.player_role_auto"):
        assert before[rel] == after[rel], rel
    fit = json.loads(conn.execute("SELECT value FROM etl.setting WHERE key = 'level_fit'").fetchone()[0])["cup"]
    # 4 jogos por par e por ano; só A x B1 tem os dois times em liga (o terceiro time não tem)
    assert fit["peso"] == 1.0 and 0 < fit["contam"] <= 8 < fit["com_estatistica"]


def test_scorer_rebuilds_the_season_score(leagues):
    """A régua refeita em blocks.py tem que dar o mesmo score mundo que o SQL do mart."""
    sc = blocks.Scorer(leagues)
    diffs = []
    for pid, comp, season, adj in leagues.execute(
            """SELECT player_id, competition_id, season, score_adj_base::float FROM mart.player_card
               WHERE score_adj_base BETWEEN 2 AND 98"""):
        s = sc.sigma((pid, comp, season))
        if s is not None:
            diffs.append(level.to_score(s) - adj)
    print(sorted(diffs)[:5], sorted(diffs)[-5:], sum(diffs) / len(diffs))
    assert len(diffs) > 30 and max(map(abs, diffs)) < 0.35       # sobra só o arredondamento das casas gravadas no mart


def test_opponent_discount_follows_the_shrinkage(leagues):
    """Se o grupo rende d a mais em toda métrica (em σ, sem puxada), o σ da temporada sobe share × d, não a fração
    crua dos minutos."""
    sc = blocks.Scorer(leagues)
    key = next(k for k, b in sc.base.items() if b[0] != "gk" and b[1] > 900 and sc.sigma(k) is not None)
    role, mins, ms = sc.base[key]
    acc = blocks.empty()
    acc["min"] = 450
    mets = [m for m in ms if m in blocks.METRICS and sc.kind[m][1] == "per90" and sc.ref[(key[2], role, m)][1] > 1e-6]
    for m in mets:
        d = sc.kind[m][0]
        s_att, s_oth = sc.strength[key[1]]
        from moneyball.metrics import league_strength
        s = league_strength(m, s_att, s_oth)
        up = 0.05 * sc.ref[(key[2], role, m)][1] * d / (s if d == 1 else 1 / s)
        acc["x"][m] = [(ms[m][0] + up) * 450, 450]
    got, full = sc.pooled(key, acc, 1.0) - sc.sigma(key), sc.raw(key, acc) - sc.sigma(key)
    lo, hi = (f(450 / (ms[m][1] + ms[m][2] + 450) for m in mets) for f in (min, max))
    assert full > 0 and lo - 1e-9 <= got / full <= hi + 1e-9
    assert lo <= sc.share(key, acc, 1.0) <= hi < 450 / (mins + 450) + 1e-9
    assert math.isclose(got / full, sc.share(key, acc, 1.0), rel_tol=0.05)


def test_goalkeepers_use_their_league_plus_the_gap(leagues):
    """O score mundo do goleiro é o da liga dele mais a distância da liga; ninguém de linha muda com ela."""
    conn = leagues  # noqa: F811
    b = conn.execute("SELECT internal_id FROM core.external_id WHERE entity = 'competition' AND external_id = '72'").fetchone()[0]
    get = lambda: {r[:3]: r[3:] for r in conn.execute(
        """SELECT player_id, competition_id, season, position_group IN ('gk', 'GK'), score_base::float, score_adj_base::float,
                  score_country_base::float FROM mart.player_card WHERE score_adj_base IS NOT NULL""")}
    with conn.transaction():
        conn.execute("UPDATE mart.gk_league_gap SET gap = 0")
        conn.execute("SELECT mart.refresh()")
    flat = get()
    with conn.transaction():
        conn.execute("UPDATE mart.gk_league_gap SET gap = -1 WHERE competition_id = %s", (b,))
        conn.execute("SELECT mart.refresh()")
    low = get()
    gk = [k for k in flat if flat[k][0]]
    assert gk and all(flat[k] == low[k] for k in flat if not flat[k][0])
    for i in (2, 3):       # mundo e país
        assert all(low[k][i] < flat[k][i] for k in gk if k[1] == b and 1 < flat[k][i] < 99)
        assert all(low[k][i] > flat[k][i] for k in gk if k[1] != b and 1 < flat[k][i] < 99)
    # mesma liga e ano: a ordem no mundo é a da liga
    for x in gk:
        assert all((low[x][1] - low[y][1]) * (low[x][2] - low[y][2]) >= 0 for y in gk if x[1:] == y[1:])
    sc = blocks.Scorer(conn)
    checked = [abs(level.to_score(sc.sigma(k)) - low[k][2]) for k in gk if 2 < low[k][2] < 98]
    assert checked and max(checked) < 0.5


def test_cup_in_match_files(leagues):
    conn = leagues  # noqa: F811
    load_cup(conn)
    db.refresh_mart(conn)
    out = matches.build(conn)
    cups = [(pid, s) for pid, d in out.items() for s in d["s"] if s.get("cup")]
    assert cups and {s["cup"] for _, s in cups} == {"Copa do Brasil"}
    assert all(r[3] is None and r[16] >= 20 for _, s in cups for r in s["rows"])
    assert {s["team"] for _, s in cups} == {"Time A", "B1"}      # time sem liga não gera arquivo
    assert all(any(x["season"] == s["season"] and x["team"] == s["team"] and "cup" not in x for x in out[pid]["s"]) for pid, s in cups)
    assert all(r[3] in (1, 2, 3) for d in out.values() for s in d["s"] if not s.get("cup") for r in s["rows"])


def test_cup_load_is_incremental_and_skips_transfers(leagues):
    conn = leagues  # noqa: F811
    res = ingest_cups(conn, cup_api(), [73], SEASON)
    assert [r["season"] for r in res] == [SEASON] and res[0]["status"] == "ok"
    assert count(conn, "SELECT count(*) FROM core.player_season_stats JOIN core.competition USING (competition_id) WHERE kind = 'Cup'") == 0
    assert cup_seasons(conn, 73, 2024, SEASON) == [2024, 2025, SEASON]
    assert ingest_lineups(conn, cup_api(2025), 73, 2025)["status"] == "ok"
    assert cup_seasons(conn, 73, 2024, SEASON) == [2024, SEASON]   # encerrada e carregada depois do fim: não volta
    # carga feita com a temporada ainda em andamento não conta como completa
    conn.execute("UPDATE etl.load_run SET finished_at = '2025-06-01' WHERE params->>'league' = '73' AND params->>'season' = '2025'")
    assert cup_seasons(conn, 73, 2024, SEASON) == [2024, 2025, SEASON]
    api = cup_api()
    sync_api_transfers(conn, api)
    assert len({p["team"] for e, p in api.calls if e == "transfers"}) == 6   # os 6 times das ligas; nada do time só da copa


def test_cup_stays_out_of_the_weight_fit(leagues):
    from moneyball.weights import Data
    before = Data(leagues)
    load_cup(leagues)
    leagues.execute("SELECT mart.refresh()")
    assert count(leagues, "SELECT count(*) FROM mart.team_season_result JOIN core.competition USING (competition_id) WHERE kind = 'Cup'") > 0
    after = Data(leagues)
    assert before.y and (before.y, before.y_xg, before.complete) == (after.y, after.y_xg, after.complete)


def test_big_games_only_measures(leagues):
    from moneyball import biggames
    before = snapshot(leagues)
    res = biggames.evaluate(leagues)
    assert set(res["topo"]["ganho_pct"]) <= {str(w) for w in biggames.WEIGHTS} and snapshot(leagues) == before

from moneyball.transform import league_rows, merge_team_stats, payload_hash, player_rows

from fake_api import LEAGUE, SEASON, leagues_body, players_pages


def test_payload_hash_ignores_key_order():
    assert payload_hash({"a": 1, "b": [1, 2]}) == payload_hash({"b": [1, 2], "a": 1})


def test_league_rows():
    comp, seasons = league_rows(leagues_body()["response"][0])
    assert comp == {"external_id": "71", "name": "Serie A", "country": "Brazil", "kind": "League", "logo_url": "x.png"}
    assert [s["season"] for s in seasons] == [2025, 2024, 2026]
    assert seasons[2]["is_current"] is True


def test_player_rows_keeps_only_requested_competition():
    items = players_pages()[0]["response"]
    player, teams, stats = player_rows(items[4], LEAGUE, SEASON)
    assert player["external_id"] == "50004"
    assert player["height_cm"] == 181 and player["weight_kg"] == 77
    assert len(stats) == 1  # a linha da liga 73 fica de fora


def test_transfer_gives_two_team_rows():
    items = players_pages()[0]["response"]
    _, teams, stats = player_rows(items[3], LEAGUE, SEASON)
    assert len({t["external_id"] for t in teams}) == 2
    assert len(stats) == 2


def test_api_spelling_and_clamps():
    item = players_pages()[0]["response"][0]
    st = item["statistics"][0]
    st["games"]["appearences"] = 7
    st["penalty"]["commited"] = 2
    st["shots"] = {"total": 3, "on": 5}  # inconsistente na fonte
    _, _, stats = player_rows(item, LEAGUE, SEASON)
    assert stats[0]["appearances"] == 7
    assert stats[0]["pen_committed"] == 2
    assert stats[0]["shots_on"] == 3
    assert isinstance(stats[0]["rating"], float)


def test_bad_values_become_none():
    item = players_pages()[0]["response"][0]
    item["player"]["height"] = "1 cm"
    item["statistics"][0]["games"]["minutes"] = "abc"
    player, _, stats = player_rows(item, LEAGUE, SEASON)
    assert player["height_cm"] is None
    assert stats[0]["minutes"] is None


def test_merge_team_stats_sums_duplicates():
    a = {"team_external_id": "1", "minutes": 90, "goals": 1, "captain": False, "position": "Attacker"}
    b = {"team_external_id": "1", "minutes": 45, "goals": 0, "captain": True, "position": None}
    out = merge_team_stats([a, b])
    assert len(out) == 1 and out[0]["minutes"] == 135 and out[0]["goals"] == 1


def test_slot_role_by_formation():
    from moneyball.transform import slot_role as s
    roles = lambda f, gs: [s(f, g) for g in gs]  # noqa: E731
    assert roles("4-2-3-1", ["1:1", "2:1", "2:2", "2:3", "2:4", "3:1", "3:2", "4:1", "4:2", "4:3", "5:1"]) == \
        ["gk", "fb", "cb", "cb", "fb", "dm", "dm", "w", "am", "w", "st"]
    assert roles("4-3-3", ["3:1", "3:2", "3:3", "4:1", "4:2", "4:3"]) == ["b2b", "dm", "b2b", "w", "st", "w"]
    assert roles("4-4-2", ["3:1", "3:2", "4:1"]) == ["w", "b2b", "st"]
    # três zagueiros: as pontas da linha de 5 são alas (laterais)
    assert roles("3-5-2", ["2:1", "3:1", "3:3", "3:5"]) == ["cb", "fb", "dm", "fb"]
    assert roles("3-4-2-1", ["3:1", "3:2", "4:1", "5:1"]) == ["fb", "b2b", "am", "st"]
    assert roles("4-1-4-1", ["3:1", "4:1", "4:2"]) == ["dm", "w", "b2b"]
    assert roles("4-1-2-1-2", ["3:1", "4:2", "5:1", "6:2"]) == ["dm", "b2b", "am", "st"]
    assert roles("5-3-2", ["2:1", "2:3", "3:2"]) == ["fb", "cb", "dm"]


def test_slot_role_rejects_bad_input():
    from moneyball.transform import slot_role as s
    assert s("4-4-2", "9:1") is None          # linha que não existe
    assert s("4-4-2", "2:5") is None          # coluna que não existe
    assert s("4-4-3", "1:1") is None          # não soma 11
    assert s(None, "1:1") is None and s("4-4-2", None) is None and s("x", "1:1") is None


def test_lineup_rows():
    from moneyball.transform import lineup_rows
    rows = lineup_rows([{"team": {"id": 1, "name": "A"}, "formation": "4-4-2",
                         "startXI": [{"player": {"id": 10, "name": "G", "pos": "G", "grid": "1:1"}},
                                     {"player": {"id": 11, "name": "Z", "pos": "D", "grid": "2:2"}},
                                     {"player": {"id": None, "name": "?", "grid": "2:3"}}],
                         "substitutes": [{"player": {"id": 12, "name": "R", "pos": "M", "grid": None}},
                                         {"player": {"id": 11, "name": "Z", "pos": "D", "grid": None}}]}])
    by = {r["player_external_id"]: r for r in rows}
    assert set(by) == {"10", "11", "12"}
    assert by["10"]["slot_role"] == "gk" and by["11"]["slot_role"] == "cb" and by["11"]["starter"]  # titular vence
    assert by["12"]["slot_role"] is None and not by["12"]["starter"] and by["12"]["grid_row"] is None
def test_shootout_penalties_are_not_goals():
    from moneyball.transform import goal_rows
    ev = lambda minute, detail="Penalty", comments=None: {"time": {"elapsed": minute}, "team": {"id": 1}, "type": "Goal",
                                                           "detail": detail, "comments": comments}
    rows = goal_rows([ev(30), ev(120, comments="Penalty Shootout"), ev(120, "Missed Penalty", "Penalty Shootout")])
    assert len(rows) == 1

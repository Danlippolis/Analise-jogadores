from moneyball.transform import league_rows, merge_team_stats, payload_hash, player_rows

from fake_api import LEAGUE, SEASON, leagues_body, players_pages


def test_payload_hash_ignores_key_order():
    assert payload_hash({"a": 1, "b": [1, 2]}) == payload_hash({"b": [1, 2], "a": 1})


def test_league_rows():
    comp, seasons = league_rows(leagues_body()["response"][0])
    assert comp == {"external_id": "71", "name": "Serie A", "country": "Brazil", "kind": "League", "logo_url": "x.png"}
    assert [s["season"] for s in seasons] == [2025, 2026]
    assert seasons[1]["is_current"] is True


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

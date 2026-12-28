import random

from moneyball.gk_level import by_country, error, gaps, pairs, persistence


def world(n_move=400, gap=-0.8, seed=1):
    """Goleiros com talento fixo; a liga 72 é 0,8 desvio mais fraca. σ na liga = talento − média da liga + acaso."""
    rnd, g, rows = random.Random(seed), {"71": 0.0, "72": gap}, []
    for pid in range(1200):
        a = rnd.choice(["71", "72"])
        b = ("72" if a == "71" else "71") if pid < n_move else a
        talent = g[a] + rnd.gauss(0, 0.7)
        for season, lg in ((2024, a), (2025, b)):
            rows.append((pid, lg, season, "gk", 2700, talent - g[lg] + rnd.gauss(0, 0.7)))
    return rows


def test_gap_recovered_from_movers():
    stay, move = pairs(world())
    assert len(stay) == 800 and len(move) == 400
    beta = persistence(stay)
    assert 0.4 < beta < 0.6                                    # metade do que se vê num ano é talento
    g = gaps(move, beta, ["72"])
    assert abs(g["72"] + 0.8) < 0.12 and g["71"] == 0
    assert error(move, beta, lambda pid: g) < error(move, beta, lambda pid: {})


def test_few_movers_stay_near_the_field_gap():
    stay, move = pairs(world(n_move=4))
    g = gaps(move, persistence(stay), ["72", "39"], {"72": -0.5, "39": 0.6}, 40)
    assert abs(g["72"] + 0.5) < 0.15 and abs(g["39"] - 0.6) < 1e-3   # sem troca nenhuma: a distância dos de linha
    assert persistence(stay[:10]) == 0.0
    assert gaps([], 0.0, ["72"])["72"] == 0.0


def test_pairs_need_consecutive_seasons_and_same_role():
    rows = [(1, "71", 2023, "gk", 1000, 0.1), (1, "72", 2025, "gk", 1000, 0.2), (2, "71", 2023, "cb", 1000, 0.1), (2, "72", 2024, "dm", 1000, 0.1)]
    assert pairs(rows) == ([], [])


def test_distance_only_inside_a_country():
    stay, move = pairs(world())
    beta, field = persistence(stay), {"71": 0.0, "72": -0.7, "39": 1.0, "40": 0.2}
    g = by_country(move, beta, field, {"71": "Brazil", "72": "Brazil", "39": "England", "40": "England"}, 40)
    assert g["71"] == g["39"] == 0.0                            # ligas principais: iguais entre países
    assert abs(g["72"] + 0.8) < 0.15 and abs(g["40"] + 0.8) < 1e-3  # sem troca: a distância dos de linha até a principal

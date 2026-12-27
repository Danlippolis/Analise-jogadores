from moneyball.biggames import loso
from moneyball.cup import league_gaps, pick_weight


def test_weight_needs_gain_out_of_sample():
    good = {0.0: {s: 10.0 for s in range(2023, 2027)}, 0.5: {s: 9.0 for s in range(2023, 2027)}, 1.0: {s: 9.5 for s in range(2023, 2027)}}
    w, info = pick_weight(good)
    assert w == 0.5 and info["ligado"] and info["ganho_fora_pct"] == 10.0
    # o ganho vem de uma temporada só: melhor na soma, mas não se repete
    luck = {0.0: {s: 10.0 for s in range(2023, 2027)}, 0.5: {2023: 5.0, 2024: 10.5, 2025: 10.5, 2026: 10.5}}
    w, info = pick_weight(luck)
    assert w == 0.0 and info["melhor"] == 0.5 and not info["ligado"]
    assert pick_weight({0.0: {2026: 10.0}, 1.0: {2026: 1.0}})[0] == 0.0      # uma temporada não basta
    assert pick_weight({0.0: {}, 1.0: {}})[0] == 0.0                          # sem copa nenhuma


def test_league_gap_discounts_each_team():
    # liga 1 x liga 2: mandante da liga 1 ganha por 2, sendo 0,5 melhor que a média da liga dele
    fx = [(2026, 10, 20, 2, 0)] * 20
    gaps = league_gaps(fx, {(10, 2026): 1, (20, 2026): 2}, {(10, 1, 2026): 0.5, (20, 2, 2026): 0.0})
    assert gaps[(1, 2)] == (1.5, 20) and gaps[(2, 1)] == (-1.5, 20)
    assert league_gaps(fx[:19], {(10, 2026): 1, (20, 2026): 2}, {(10, 1, 2026): 0.5, (20, 2, 2026): 0.0}) == {}
    assert league_gaps([(2026, 10, 99, 2, 0)] * 30, {(10, 2026): 1}, {(10, 1, 2026): 0.5}) == {}


def test_loso_perfect_line():
    data = [(2023 + i % 3, float(i), 2.0 * i + 1, 900.0) for i in range(90)]
    out = loso(data)
    assert set(out) == {2023, 2024, 2025} and max(out.values()) < 1e-6

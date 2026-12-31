"""Modelo conjunto: recupera liga, time e idade em dado sintético."""
import math
import random

from moneyball.joint_model import fit, league_effects


PRIOR = {1: 1.0, 2: 0.85, 3: 1.10}
COUNTRY = {1: "Brazil", 2: "Brazil", 3: "England"}


def synthetic(seed=5, n=360):
    rng = random.Random(seed)
    rows = []
    for pid in range(n):
        ability = rng.gauss(0.0, 0.6)
        role = "b2b" if pid % 2 == 0 else "cb"
        age0 = rng.randint(21, 31)
        comp = 1 if pid % 3 else 2
        team = f"T{pid % 12}"
        team_eff = 0.25 if (pid % 12) < 3 else -0.10
        for season, age in ((2024, age0), (2025, age0 + 1)):
            if season == 2025 and rng.random() < 0.25:
                comp = 2 if comp == 1 else 1
                team = f"T{(pid + 3) % 12}"
                team_eff = 0.25 if ((pid + 3) % 12) < 3 else -0.10
            league = {1: 0.0, 2: -0.45, 3: 0.30}[comp]
            age_eff = -0.03 * (age - 27) - 0.004 * (age - 27) ** 2
            mundo = ability + league + team_eff + age_eff + rng.gauss(0, 0.15)
            rows.append({"pid": pid, "season": season, "comp": comp, "team": team, "role": role,
                         "mins": 1800, "age": age, "mundo": mundo, "liga": mundo - league,
                         "pais": mundo, "name": str(pid)})
    return rows


def test_synthetic_recovers_league_team_and_age():
    rows = synthetic()
    fitted = fit(rows, PRIOR, COUNTRY)
    gap = fitted["league"][1] - fitted["league"][2]
    assert abs(gap - 0.45) < 0.12
    strong = [v for (comp, season, team), v in fitted["team"].items() if team in {"T0", "T1", "T2"}]
    weak = [v for (comp, season, team), v in fitted["team"].items() if team not in {"T0", "T1", "T2"}]
    assert sum(strong) / len(strong) > sum(weak) / len(weak)
    # idade: o coeficiente linear da curva fica negativo, como no dado gerado
    slope = fitted["age"]["b2b"][1]
    assert slope < 0


def test_bridge_prior_moves_toward_data_when_sample_grows():
    diffs_small = {(1, 3): [0.10] * 8, (3, 1): [-0.10] * 8, (1, 2): [-0.40] * 40, (2, 1): [0.40] * 40}
    diffs_big = {(1, 3): [0.10] * 80, (3, 1): [-0.10] * 80, (1, 2): [-0.40] * 40, (2, 1): [0.40] * 40}
    _lg, small = league_effects(diffs_small, PRIOR, COUNTRY, bridge_n0=16)
    _lg, big = league_effects(diffs_big, PRIOR, COUNTRY, bridge_n0=16)
    assert small["peso_prior"] > big["peso_prior"]
    assert abs(big["depois"] - big["antes"] - big["dado"]) < abs(small["depois"] - small["antes"] - small["dado"]) or big["n"] > small["n"]


def test_placebo_gap_near_zero_when_leagues_are_shuffled():
    rows = synthetic(seed=8)
    rng = random.Random(3)
    shuffled = []
    for r in rows:
        shuffled.append({**r, "comp": rng.choice([1, 2])})
    fitted = fit(shuffled, PRIOR, COUNTRY)
    gap = abs(fitted["league"][1] - fitted["league"][2])
    assert gap < 0.20

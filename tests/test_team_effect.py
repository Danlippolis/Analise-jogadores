"""Força do time: o controle recupera o residual de liga quando o time também muda."""
import random

from moneyball.team_effect import analyze, fit_residual, z_within


def test_z_is_within_league_season():
    z = z_within({(1, 2024, "A"): 1.0, (1, 2024, "B"): -1.0, (2, 2024, "C"): 4.0, (2, 2024, "D"): 2.0})
    assert abs(z[(1, 2024, "A")] + z[(1, 2024, "B")]) < 1e-9
    assert z[(1, 2024, "A")] > 0
    assert z[(2, 2024, "C")] > z[(2, 2024, "D")]


def synthetic(seed=9, n=420):
    """Liga fraca infla o score mundo. Time forte também. Quem sobe sai de time forte."""
    rng = random.Random(seed)
    seasons, strength = [], {}
    prior_gap = 0.40          # residual verdadeiro da liga, em σ, ao sair da liga 2
    team_beta = 0.30          # σ de score mundo por z do time
    for pid in range(n):
        ability = rng.gauss(0.0, 0.55)
        role = "b2b" if pid % 2 == 0 else "cb"
        origin = 2 if pid % 3 == 0 else 1
        z0 = rng.gauss(0.6 if origin == 2 else -0.2, 0.4)
        noise0 = rng.gauss(0.0, 0.25)
        mundo0 = ability + noise0 + team_beta * z0 - (prior_gap if origin == 2 else 0.0)
        liga0 = ability + noise0 + team_beta * z0
        seasons.append({"pid": pid, "comp": origin, "season": 2024, "minutes": 1800, "role": role,
                        "liga": liga0, "mundo": mundo0, "age": 25, "nivel": ability, "z": z0})
        strength[(pid, 2024)] = z0
        score_t = mundo0
        moved = rng.random() < (0.15 + 0.45 * (1 / (1 + pow(2.718, -2 * score_t))))
        dest = (1 if origin == 2 else 2) if moved else origin
        # Quem sobe cai de time; quem desce sobe de time.
        if dest == origin:
            z1 = z0 + rng.gauss(0.0, 0.25)
        elif dest == 1:
            z1 = rng.gauss(-0.5, 0.35)
        else:
            z1 = rng.gauss(0.5, 0.35)
        noise1 = rng.gauss(0.0, 0.25)
        mundo1 = ability + noise1 + team_beta * z1 - (prior_gap if dest == 2 else 0.0)
        liga1 = ability + noise1 + team_beta * z1
        seasons.append({"pid": pid, "comp": dest, "season": 2025, "minutes": 1800, "role": role,
                        "liga": liga1, "mundo": mundo1, "age": 26, "nivel": ability, "z": z1})
        strength[(pid, 2025)] = z1
    return seasons, strength


def test_controlling_team_recovers_league_residual():
    seasons, strength = synthetic()
    prior = {1: 1.0, 2: 0.85}
    names = {1: "A", 2: "B"}
    country = {1: "Brazil", 2: "Brazil"}
    res = analyze(seasons, strength, prior, names, country, boot=80, seed=4)
    fit = res["residual"]
    assert res["altera_gamma"] is False and res["altera_score"] is False
    assert fit["n"] >= 40
    # Sem controlar o time, a queda de força de quem sobe esconde parte do residual.
    # Com controle, o γ ajustado fica mais perto do vão de liga do que o γ bruto.
    dln = __import__("math").log(1.0) - __import__("math").log(0.85)
    true_gamma = -0.40 / dln
    assert abs(fit["gamma_ajustado"] - true_gamma) < abs(fit["gamma_base"] - true_gamma)
    assert abs(fit["gamma_ajustado"] - true_gamma) < 0.8
    assert fit["beta_time"] is not None and fit["beta_time"] < 0
    # Placebo entre quem ficou não cria residual de liga.
    assert res["placebo"]["n"] >= 30
    lo, hi = res["placebo"]["gamma_ajustado_ic95"]
    assert lo < 0 < hi or abs(res["placebo"]["gamma_ajustado"]) < 0.8


def test_fit_marks_fraction_unreadable_when_baseline_crosses_zero():
    rows = []
    rng = random.Random(1)
    for i in range(80):
        dln = 0.1 if i % 2 == 0 else -0.1
        rows.append({"pid": i, "dln": dln, "did_team": rng.gauss(0, 1),
                     "neg_mundo": rng.gauss(0, 0.4)})
    fit = fit_residual(rows, boot=80, seed=2)
    assert fit["fracao_interpretavel"] is False
    assert fit["fracao"] is None

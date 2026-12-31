"""Efeito de liga com controle: o método recupera um vão conhecido e o método sem controle erra."""
import math
import random

from moneyball.league_effect import analyze, match_controls, sense, transitions
from moneyball.level import sigma, to_score


PRIOR = {1: 1.0, 2: 0.85}
NAMES = {1: "BRA-A", 2: "BRA-B"}
TRUE_GAP = 0.50          # σ a mais na liga fraca, para a mesma habilidade
DLN = math.log(0.85) - math.log(1.0)
TRUE_GAMMA = TRUE_GAP / (math.log(1.0) - math.log(0.85))


def _season(pid, comp, season, ability, noise, minutes=1800, role="b2b", age=25):
    # Enquanto está na liga fraca, a mesma habilidade rende TRUE_GAP σ a mais na régua da liga.
    # O pareamento é dentro da liga de origem, então o deslocamento comum não entra no controle.
    liga = ability + noise + (TRUE_GAP if comp == 2 else 0.0)
    # Régua mundo sintética já desconta o vão: o residual verdadeiro é zero.
    mundo = ability + noise
    return {
        "pid": pid, "comp": comp, "season": season, "minutes": minutes, "role": role, "age": age,
        "liga": liga, "mundo": mundo, "nivel": ability + 0.25 * noise,
    }


def synthetic(seed=11, n=500):
    """Habilidade estável, ruído que não se repete, e saída selecionada pela temporada alta."""
    rng = random.Random(seed)
    rows = []
    for pid in range(n):
        ability = rng.gauss(0.0, 0.7)
        age = rng.randint(20, 32)
        role = "b2b" if pid % 2 == 0 else "cb"
        origin = 1 if pid % 3 else 2
        noise0 = rng.gauss(0.0, 0.55)
        rows.append(_season(pid, origin, 2024, ability, noise0, age=age, role=role))
        score_t = ability + noise0
        # Quase só sai quem fez temporada alta: a queda seguinte é volta à média.
        p_move = 0.02 + 0.72 * (1 / (1 + math.exp(-3.4 * (score_t - 0.35))))
        moved = rng.random() < p_move
        dest = (2 if origin == 1 else 1) if moved else origin
        noise1 = rng.gauss(0.0, 0.55)
        rows.append(_season(pid, dest, 2025, ability, noise1, age=age + 1, role=role))
        noise2 = rng.gauss(0.0, 0.55)
        score_1 = ability + noise1 + (TRUE_GAP if dest == 2 else 0.0)
        p_move2 = 0.02 + 0.72 * (1 / (1 + math.exp(-3.4 * (score_1 - 0.35))))
        dest2 = (2 if dest == 1 else 1) if rng.random() < p_move2 else dest
        rows.append(_season(pid, dest2, 2026, ability, noise2, age=age + 2, role=role))
    return rows


def test_sigma_roundtrip_avoids_score_saturation():
    assert abs(sigma(to_score(1.2)) - 1.2) < 0.02
    assert abs(sigma(to_score(-0.8)) + 0.8) < 0.02


def test_sense_uses_prior_gap():
    assert sense(0.85, 1.0) == "subiu"
    assert sense(1.10, 1.0) == "desceu"
    assert sense(1.02, 1.0) == "mesmo_nivel"


def test_control_recovers_known_league_effect_and_naive_misses():
    rows = synthetic()
    res = analyze(rows, PRIOR, NAMES, boot=120, seed=3, current_gamma=2.0)
    assert res["altera_gamma"] is False
    assert res["amostra"]["pareados"] >= 40
    got = res["gamma_liga"]["gamma"]
    # O controle recupera o γ verdadeiro.
    assert abs(got - TRUE_GAMMA) < 0.55
    lo, hi = res["gamma_liga"]["ic95"]
    assert lo - 0.15 < TRUE_GAMMA < hi + 0.15
    up = res["por_sentido"]["subiu"]
    down = res["por_sentido"]["desceu"]
    # Efeito verdadeiro: −0,50 σ ao subir, +0,50 σ ao descer.
    assert abs(up["did_liga"] + TRUE_GAP) < 0.15
    assert abs(down["did_liga"] - TRUE_GAP) < 0.15
    # Sem controle, a volta à média entra na conta: quem sobe cai demais e quem desce sobe de menos.
    assert abs(up["raw_liga"] + TRUE_GAP) > abs(up["did_liga"] + TRUE_GAP) + 0.08
    assert abs(down["raw_liga"] - TRUE_GAP) > abs(down["did_liga"] - TRUE_GAP) + 0.08
    # Residual da régua mundo sintética é perto de zero: o vão já foi descontado.
    assert abs(res["gamma_mundo_residual"]["gamma"]) < 0.7
    assert res["gamma_proposto"] < 0.7
    # Placebo entre quem ficou não inventa efeito grande.
    assert abs(res["placebo"]["did_liga"]) < 0.12
    # Subir e descer têm sinais opostos e magnitude parecida.
    assert up["did_liga"] < 0 < down["did_liga"]
    assert abs(up["did_liga"] + down["did_liga"]) < 0.25


def test_matching_balances_baseline_score():
    rows = synthetic(seed=4, n=240)
    trans = transitions(rows)
    movers = [r for r in trans if r["moved"]]
    stayers = [r for r in trans if not r["moved"]]
    matched, unmatched = match_controls(movers, stayers)
    assert matched
    gap = sum(abs(r["base_gap"]) for r in matched) / len(matched)
    assert gap < 0.18
    assert unmatched < len(movers)


def test_role_change_is_excluded_unless_asked():
    rows = synthetic(seed=5, n=80)
    rows[1]["role"] = "w"          # o mesmo jogador muda de função em 2025
    only_same = transitions(rows, same_role=True)
    any_role = transitions(rows, same_role=False)
    assert len(any_role) > len(only_same)

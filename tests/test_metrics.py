from moneyball.calibrate import _crossing
from moneyball.level import league_shift
from moneyball.metrics import (ATTACK_METRICS, adaptive_k, anchor_strength, apply_strength, blend_rate,
                               is_attack, league_strength, mix_theta)
from moneyball.xgblend import pick_alpha


def test_attack_group_covers_finishing_and_creation():
    for m in ("ga90", "goals90", "npxg90", "shots90", "key_passes90", "xag90"):
        assert is_attack(m)
    for m in ("passes90", "recoveries90", "tackles90", "duel_pct"):
        assert not is_attack(m)
    assert "goals_xg90" in ATTACK_METRICS


def test_league_strength_picks_group():
    assert league_strength("ga90", 0.90, 0.98) == 0.90
    assert league_strength("passes90", 0.90, 0.98) == 0.98
    assert league_strength("recoveries90", 0.90, 0.98) == 1.0
    assert league_strength("recoveries90", 0.90, 0.98, scale_defensive=True) == 0.98


def test_blend_rate_and_apply_strength():
    assert blend_rate(0.40, 0.10, 0.0) == 0.40
    assert abs(blend_rate(0.40, 0.10, 0.5) - 0.25) < 1e-12
    assert blend_rate(0.40, None, 0.8) == 0.40
    assert apply_strength(0.5, "per90", 1, 0.9) == 0.45
    assert abs(apply_strength(0.5, "rate", 1, 0.81) - 0.45) < 1e-12
    assert apply_strength(-0.2, "diff", 1, 0.9) == -0.2


def test_mix_theta_weights_prior():
    # Série B publicada: n=192, medido 0,968, Opta 0,853, n0=40 → mistura ~0,947
    import math
    th = mix_theta(192, math.log(0.968), 40, math.log(0.853))
    assert abs(math.exp(th) - 0.947) < 0.002
    th2 = mix_theta(192, math.log(0.968), 160, math.log(0.853))
    assert math.exp(th2) < math.exp(th)          # n0 maior puxa para o prior da Opta
    assert mix_theta(0, None, 40, math.log(0.853)) == math.log(0.853)


def test_adaptive_k_grows_when_minutes_are_short():
    assert adaptive_k(2.0, 900) == 2.0
    assert adaptive_k(2.0, 1800) == 2.0
    assert adaptive_k(2.0, 450) == 4.0
    assert adaptive_k(2.0, 100) == 6.0           # teto 3 × k


def test_pick_alpha_prefers_xg_when_goals_are_noisy():
    # xG estável; gols = xG + ruído que não se repete no ano seguinte
    pairs = []
    for i in range(120):
        xg = 0.10 + (i % 10) * 0.02
        noise = 0.15 if i % 2 == 0 else -0.10
        g = max(0.0, xg + noise)
        nxt = xg + 0.05                         # o ano seguinte acompanha o xG, não o ruído
        pairs.append((g, xg, g + 0.08, nxt + 0.08))
    alpha, info = pick_alpha(pairs)
    assert info["pares"] == 120
    assert alpha >= 0.5
    assert info["mse"] < info["mse_gols"]
    assert pick_alpha(pairs[:10])[0] == 0.0      # poucos pares: não mistura


def test_anchor_keeps_serie_b_near_opta():
    # λ baixo deixava a Série B em 0,993; a faixa de 5% em torno de 0,853 segura em 0,896
    assert abs(anchor_strength(0.993, 0.853, 0.05) - 0.853 * 1.05) < 1e-12
    assert abs(anchor_strength(0.993, 0.853, 0.05) - 0.896) < 0.001
    assert anchor_strength(0.870, 0.853, 0.05) == 0.870
    # Premier achatada em 1,021 sobe para o piso da faixa do prior 1,098
    assert abs(anchor_strength(1.021, 1.098, 0.05) - 1.098 / 1.05) < 1e-12


def test_league_shift_never_rewards_weaker_league():
    # γ ≥ 0: Série B (0,853) desce, Premier (1,098) sobe, referência fica igual
    assert league_shift(2.0, 0.853) < 0
    assert league_shift(2.0, 1.098) > 0
    assert league_shift(2.0, 1.0) == 0
    assert league_shift(-3.5, 0.853) == 0          # γ negativo é travado em 0
    # mesmo nível bruto: o da Série B fica abaixo do da Série A
    bruto = 1.2
    assert bruto + league_shift(2.0, 0.853) < bruto + league_shift(2.0, 1.0)


def test_level_scale_crossing_still_holds():
    assert abs(_crossing([(0, -40), (0.2, -10), (0.4, 10), (1, 70)]) - 0.3) < 1e-9

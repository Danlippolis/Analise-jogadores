"""Grupos de métrica, mistura gols/xG e puxada do nível.

O ataque (gols, finalizações, xG, criação) cai mais ao subir de liga do que passes e ações
defensivas. Por isso o score mundo/país usa um λ para cada grupo. Os gols entram no score
misturados com o npxG: o xG da temporada t prevê melhor os gols de t+1 do que os próprios gols.
"""
from __future__ import annotations

# Ataque e criação: o cesto da calibração do nível (gols, assistências, finalizações, passes
# decisivos, dribles, faltas sofridas) mais as métricas de xG/xA/SCA da PitchAPI.
ATTACK_METRICS = frozenset({
    "goals90", "np_goals90", "assists90", "ga90", "shots90", "shots_on90",
    "shot_on_pct", "conversion", "key_passes90", "dribbles90", "fouls_drawn90",
    "npxg90", "npxg_shot", "goals_xg90", "xag90", "sca90", "sca_open90",
    "xt90", "passes_box90", "prog_carries90", "carries_final3_90", "xg_buildup90",
})
GOAL_METRICS = frozenset({"goals90", "np_goals90", "ga90", "conversion"})
# Volume defensivo: no dado publicado, ligas mais fortes têm MAIS desarmes e recuperações,
# não menos. Multiplicar essas métricas pela força Opta (0,853 na Série B) abre um vão maior
# que o observado. Ficam sem o fator multiplicativo; o vão de liga, se houver, entra no nível.
DEFENSIVE_VOLUME = frozenset({
    "tackles90", "interceptions90", "recoveries90", "blocks90", "clearances90",
})
XG_COVER = 0.8          # só mistura se os jogos com finalização cobrem 80%+ dos minutos
FULL = 900.0
K_CAP = 3.0             # teto da puxada adaptativa (3 × k) quando há poucos minutos na função


def is_attack(metric: str) -> bool:
    return metric in ATTACK_METRICS


def league_strength(metric: str, attack: float, other: float, scale_defensive: bool = False) -> float:
    """Força da liga a aplicar nesta métrica (ataque vs passe/ações defensivas)."""
    if metric in DEFENSIVE_VOLUME and not scale_defensive:
        return 1.0
    return float(attack if is_attack(metric) else other)


def blend_rate(observed: float, expected: float | None, share: float) -> float:
    """Mistura o observado com o esperado: (1 − α)·gols + α·xG. Sem xG ou α ≤ 0, fica o observado."""
    if expected is None or share <= 0:
        return observed
    a = min(1.0, max(0.0, float(share)))
    return (1.0 - a) * observed + a * expected


def anchor_strength(used: float, prior: float, band: float) -> float:
    """Mantém a força usada dentro de ±band em torno do prior Opta.

    band = 0,05 → Série B (prior 0,853) fica entre 0,810 e 0,896. Sem isso, um λ baixo
    achata qualquer prior e a Série B volta para perto de 1,0.
    """
    if prior <= 0 or band < 0:
        return used
    lo, hi = prior / (1.0 + band), prior * (1.0 + band)
    return min(hi, max(lo, used))


def mix_theta(n: int, theta_meas: float | None, n0: float, theta_prior: float) -> float:
    """θ = (n·θ_medido + n0·θ_Opta) / (n + n0). Sem medida, fica o prior."""
    if theta_meas is None or n <= 0:
        return theta_prior
    return (n * theta_meas + n0 * theta_prior) / (n + n0)


def adaptive_k(k: float, mins_role: float, full: float = FULL, cap: float = K_CAP) -> float:
    """Puxada mais forte quando a temporada atual tem poucos minutos na função.

    Com 900+ min vale o k calibrado; com 450 min, 2k; o teto evita que 90 min virem só a média.
    """
    if mins_role >= full:
        return k
    return min(cap * k, k * full / max(float(mins_role), 1.0))


def apply_strength(value: float, kind: str, direction: int, strength: float) -> float:
    """Leva o valor tratado à escala da referência, como mart.player_metric_adj."""
    s = float(strength)
    if kind == "per90":
        return value * s if direction == 1 else value / s
    if kind == "rate":
        root = s ** 0.5
        return value * root if direction == 1 else value / root
    if kind == "diff":
        return value
    return 6 + (value - 6) * s

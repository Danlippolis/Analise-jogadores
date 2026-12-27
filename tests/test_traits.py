"""Características de jogo (traits.py): só a conta, sem banco."""
from moneyball import traits


def _base(n=20, season=2026, role="dm"):
    roles = {(i, 1, season): role for i in range(n)}
    feats = {k: {"passes90": (30 + k[0], 30 + k[0]), "shots90": (2 - k[0] / 20, 2 - k[0] / 20)} for k in roles}
    return roles, feats


def test_ranks_ties_and_bounds():
    assert traits.ranks([1, 2, 3]) == [0, 50, 100]
    assert traits.ranks([5, 5]) == [50, 50] and traits.ranks([7]) == [50]


def test_marks_style_with_evidence_and_skips_without_data():
    roles, feats = _base()
    out = traits.score(roles, feats)
    pct, ev = out[((19, 1, 2026), "passador")]
    assert pct == 100 and ev == [["passes90", 49, 39.5]]         # valor dele e média da função
    assert out[((0, 1, 2026), "passador")][0] == 0
    assert out[((0, 1, 2026), "finaliza")][0] == 100
    # sem a medida, a característica não é avaliada; função fora da lista também não
    assert not [k for k in out if k[1] in ("cruzador", "bola_longa", "area", "gk_pes")]


def test_depth_needs_offsides():
    roles, feats = _base(role="st")
    for k in feats:
        feats[k] = {"fast_shots90": (k[0], k[0])}
    assert not [k for k in traits.score(roles, feats) if k[1] == "profundidade"]
    for k in feats:
        feats[k]["offsides90"] = (k[0], k[0])
    assert traits.score(roles, feats)[((19, 1, 2026), "profundidade")][0] == 100


def test_weakness_is_the_wrong_end_of_what_the_role_should_do():
    roles, feats = _base(role="st")
    for k in feats:
        feats[k] |= {"cards90": (k[0], k[0]), "aerial_pct": (k[0] / 20, k[0] / 20), "aerials_won90": (k[0], k[0]),
                     "tackles90": (k[0], k[0]), "interceptions90": (k[0], k[0])}
    out = traits.score(roles, feats)
    worst, best = (0, 1, 2026), (19, 1, 2026)
    assert out[(worst, "f_aereo")][0] == 100 and out[(best, "f_aereo")][0] == 0          # peso negativo: ruim é ter pouco
    assert out[(worst, "f_aereo")][1] == [["aerial_pct", 0.0, 0.475], ["aerials_won90", 0, 9.5]]
    assert out[(best, "f_cartoes")][0] == 100 and out[(best, "f_chuta")][0] == 100
    assert not [k for k in out if k[1] == "f_desarme"]                                   # não se cobra desarme de centroavante


def test_center_back_is_not_called_creative():
    roles, feats = _base(role="cb")
    for k in feats:
        feats[k]["key_passes90"] = (k[0], k[0])
    assert {k[1] for k in traits.score(roles, feats)} == {"passador"}
    assert not set(traits.TRAITS) & set(traits.WEAK)


def test_only_repeatable_traits_are_published():
    n = 80
    roles = {(i, 1, s): "dm" for i in range(n) for s in (2025, 2026)}
    same = {((i, 1, s), "passador"): (i * 100 / (n - 1), []) for i in range(n) for s in (2025, 2026)}
    noise = {((i, 1, s), "ladrao"): ((i * 100 / (n - 1)) if s == 2025 else (i * 37 % n) * 100 / (n - 1), [])
             for i in range(n) for s in (2025, 2026)}
    res = traits.stability(roles, {**same, **noise})
    assert res["passador"]["corr"] == 1 and res["passador"]["mantem_pct"] == 100 and res["passador"]["publica"]
    assert res["ladrao"]["pares"] == n and not res["ladrao"]["publica"]

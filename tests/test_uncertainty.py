from moneyball.regua import sense, suggest
from moneyball.uncertainty import band_of, half_widths, league_points, pull_factor, widen


def test_half_width_grows_when_minutes_fall():
    pairs = ([(400, 30)] * 40) + ([(2000, 12)] * 40)
    hw = half_widths(pairs, 18)
    assert hw["300-449"] > hw["1800+"]
    assert band_of(320) == "300-449"
    assert band_of(1800) == "1800+"


def test_pull_and_league_widen_the_interval():
    assert pull_factor(0.4) > pull_factor(0.9)
    assert league_points(80, 0.853, 2.0) > league_points(80, 1.0, 2.0)
    assert widen(14, 0.4, 80, 0.853, 2.0, True) > widen(14, 0.9, 80, 1.0, 2.0, False)


def test_ruler_suggestion_does_not_pick_negative_gamma():
    assert sense(0.85, 1.0) == "subiu"
    assert sense(1.10, 1.0) == "desceu"
    text = suggest({"subiu": {"n": 40, "nivel_menos_mundo": -6},
                    "desceu": {"n": 40, "nivel_menos_mundo": 6}}, 2)
    assert "alto" in text
    assert "≥ 0" in text

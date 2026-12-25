"""Produção pelo preço (value.price_peers/price_check) e teste de estilo (weights.style_test), sem banco."""
import math
import random

from moneyball import value, weights


def _rows(n=600, seed=1):
    rnd = random.Random(seed)
    rows, price = [], {}
    for i in range(n):
        lv = rnd.uniform(math.log(2e5), math.log(3e7))
        age = rnd.uniform(19, 34)
        # o preço explica pouco do score (como na Série A) e o ruído é grande
        score = 50 + 2.0 * (lv - 15) + rnd.gauss(0, 12)
        r = {"player_id": i, "comp": 1, "season": 2022 + i % 5, "group": "dm", "score": score,
             "minutes": 1500, "age": age}
        rows.append(r)
        price[(i, 1, r["season"])] = math.exp(lv)
    return rows, price


def test_price_peers_do_not_lean_on_price():
    rows, price = _rows()
    peers = value.price_peers(rows, price, 900, {1})
    ratio = {}
    for r in rows:   # a razão antiga: valor típico (só idade e liga, quase) ÷ preço
        k = (r["player_id"], r["comp"], r["season"])
        ratio[k] = 3e6 / price[k]
    chk = value.price_check(rows, price, peers, ratio, 900)
    assert chk["extra"]["passou"], chk
    assert abs(chk["value"]) < 0.1
    assert chk["baseline"] < -0.9                       # a razão antiga cai com o preço por construção
    assert all(40 <= m <= 60 for m in chk["extra"]["mediana_por_quinto_de_preco"])


def test_price_peers_rank_against_same_price():
    rows, price = _rows()
    # dois jogadores caros: um produz bem acima do que o preço costuma comprar, outro bem abaixo
    for pid, score in ((10_000, 85.0), (10_001, 25.0)):
        r = {"player_id": pid, "comp": 1, "season": 2026, "group": "dm", "score": score, "minutes": 2000, "age": 28}
        rows.append(r)
        price[(pid, 1, 2026)] = 2.5e7
    peers = value.price_peers(rows, price, 900, {1}, fee={(10_000, 1, 2026): 2e5})
    hi, lo = peers[(10_000, 1, 2026)], peers[(10_001, 1, 2026)]
    assert hi[0] >= 90 and lo[0] <= 10
    assert 45 < hi[1] < 65                               # score esperado no preço: perto da linha, não do extremo
    assert hi[3] >= hi[0] and hi[4] < hi[1]              # pelo valor pago (barato), esperava-se menos dele


def test_price_peers_need_a_pool():
    rows, price = _rows(n=20)
    assert value.price_peers(rows, price, 900, {1}) == {}


class _Data(weights.Data):
    def __init__(self, seed=3):   # sem banco: times com volantes; 'passes90' acompanha o saldo, 'duel_pct' é ruído
        rnd = random.Random(seed)
        self.y, self.pct, self.roster = {}, {}, {}
        talent = {}
        for season in (2023, 2024, 2025):
            for t in range(120):
                key = (t, 1, season)
                q = rnd.gauss(0, 1)
                self.y[key] = q
                self.roster[key] = []
                for j in range(2):
                    pid = t * 10 + j
                    talent.setdefault(pid, rnd.gauss(0, 1))
                    pk = (pid, 1, season)
                    self.pct[pk] = {"role": "dm", "m": {
                        "passes90": max(0, min(100, 50 + 12 * q + 12 * talent[pid] + rnd.gauss(0, 8))),
                        "duel_pct": max(0, min(100, 50 + rnd.gauss(0, 25))),
                    }}
                    self.roster[key].append((pk, 1000))


def test_style_test_drops_noise_and_keeps_signal():
    d = _Data()
    keys = [k for k in d.y if k[2] == 2025]
    res = weights.style_test(d, {"dm": {"passes90": 1.0, "duel_pct": 0.6}}, keys)
    assert res["dm"]["fora"] == ["duel_pct"]
    assert res["dm"]["sem_as_que_sairam"]["time"] >= res["dm"]["com_todas"]["time"]


def test_style_test_keeps_metric_that_tracks_results():
    d = _Data()
    for p in d.pct.values():          # agora o duelo também acompanha o time (e o próprio jogador)
        p["m"]["duel_pct"] = p["m"]["passes90"]
    keys = [k for k in d.y if k[2] == 2025]
    res = weights.style_test(d, {"dm": {"passes90": 1.0, "duel_pct": 0.6}}, keys)
    assert res["dm"]["fora"] in ([], ["duel_pct"])   # cópia exata: tirar não muda nada, pode sair
    for p in d.pct.values():
        p["m"]["passes90"] = 50.0 + (p["m"]["passes90"] - 50) * 0.1 + random.Random(id(p)).gauss(0, 20)
    res = weights.style_test(d, {"dm": {"passes90": 1.0, "duel_pct": 0.6}}, keys)
    assert "duel_pct" not in res["dm"]["fora"]


def _adv_data(seed=5):
    """Volantes com 'passes90' (já no score) parcial; 'prog_passes90' acompanha o saldo e é do jogador (estável);
    'xt90' é ruído. As métricas da PitchAPI só existem em 2025 e 2026."""
    d = _Data(seed)
    rnd = random.Random(seed + 1)
    talent2 = {}
    for season in (2026,):
        for t in range(120):
            key = (t, 1, season)
            d.y[key] = rnd.gauss(0, 1)
            d.roster[key] = []
            for j in range(2):
                pk = (t * 10 + j, 1, season)
                d.pct[pk] = {"role": "dm", "m": {"passes90": 50 + rnd.gauss(0, 15)}}
                d.roster[key].append((pk, 1000))
    for (pid, comp, season), p in d.pct.items():
        if season < 2025:
            continue
        q = d.y[(pid // 10, comp, season)]
        talent2.setdefault(pid, rnd.gauss(0, 1))
        p["m"]["prog_passes90"] = max(0, min(100, 50 + 12 * q + 14 * talent2[pid] + rnd.gauss(0, 6)))
        p["m"]["xt90"] = max(0, min(100, 50 + rnd.gauss(0, 25)))
    return d


def test_adv_test_adds_signal_and_skips_noise():
    d = _adv_data()
    test_keys = [k for k in d.y if k[2] == 2025]
    next_keys = [k for k in d.y if k[2] == 2026]
    res = weights.adv_test(d, {"dm": {"passes90": 1.0}}, test_keys, next_keys)
    r = res["dm"]
    assert r["entram"] == ["prog_passes90"]
    assert r["com_as_que_entraram"]["time"] >= r["sem"]["time"] + weights.ADV_GAIN
    assert r["peso"] == 1.0 and r["times_seguinte"] == 120
    assert "xt90" in r["com_cada"] and "xt90" not in r["entram"]


def test_adv_test_needs_confirmation_next_season():
    d = _adv_data()
    for (pid, comp, season), p in d.pct.items():   # em 2026 a métrica vira ruído: não confirma
        if season == 2026:
            p["m"]["prog_passes90"] = 50 + random.Random(pid).gauss(0, 25)
    test_keys = [k for k in d.y if k[2] == 2025]
    next_keys = [k for k in d.y if k[2] == 2026]
    res = weights.adv_test(d, {"dm": {"passes90": 1.0}}, test_keys, next_keys)
    assert res["dm"]["entram"] == []


def test_adv_test_rejects_team_driven_metric(monkeypatch):
    """'sca90' aqui é do time (segue o saldo do time em que o jogador está): melhora a correlação com o saldo e é
    estável para quem fica, mas some para quem troca de time, e por isso fica fora."""
    rnd = random.Random(11)
    d = _Data(11)
    for key in [k for k in d.y if k[2] == 2025]:
        d.y[(key[0], 1, 2026)] = 0.8 * d.y[key] + 0.6 * rnd.gauss(0, 1)
    d.team_of = {}
    for t in range(120):
        for j in range(2):
            pid = t * 10 + j
            d.team_of[(pid, 2025)] = t
            d.team_of[(pid, 2026)] = (t + 37) % 120 if j == 1 and t % 3 == 0 else t   # 40 trocam de time
    for t in range(120):
        d.roster[(t, 1, 2026)] = []
    talent = {pid: rnd.gauss(0, 1) for pid in range(1200)}
    for (pid, season), t in d.team_of.items():
        pk = (pid, 1, season)
        q = d.y[(t, 1, season)]
        d.pct[pk] = {"role": "dm", "m": {
            "passes90": max(0, min(100, 50 + 6 * q + 10 * talent[pid] + rnd.gauss(0, 10))),
            "sca90": max(0, min(100, 50 + 20 * q + rnd.gauss(0, 4)))}}
        if season == 2026:
            d.roster[(t, 1, 2026)].append((pk, 1000))
    test_keys = [k for k in d.y if k[2] == 2025]
    next_keys = [k for k in d.y if k[2] == 2026]
    res = weights.adv_test(d, {"dm": {"passes90": 1.0}}, test_keys, next_keys)
    r = res["dm"]["com_cada"]["sca90"]
    assert res["dm"]["entram"] == [] and r["pares_mudou"] >= weights.ADV_MOVED_MIN
    assert r["estab_mudou"] < r["estab_mudou_sem"] - weights.ADV_MOVED_TOL
    monkeypatch.setattr(weights, "ADV_MOVED_MIN", 10_000)   # sem o critério de quem trocou de time, ela entraria
    assert weights.adv_test(d, {"dm": {"passes90": 1.0}}, test_keys, next_keys)["dm"]["entram"] == ["sca90"]


def test_adv_test_uses_xg_target_when_covered():
    d = _adv_data()
    test_keys = [k for k in d.y if k[2] == 2025]
    next_keys = [k for k in d.y if k[2] == 2026]
    d.y_xg = {k: v for k, v in d.y.items()}
    assert weights.adv_test(d, {"dm": {"passes90": 1.0}}, test_keys, next_keys)["dm"]["alvo"] == "saldo de xG"
    d.y_xg = {k: v for k, v in list(d.y.items())[:10]}
    assert weights.adv_test(d, {"dm": {"passes90": 1.0}}, test_keys, next_keys)["dm"]["alvo"] == "saldo de gols"


def test_adv_test_skips_near_copy_of_weighted_metric():
    d = _adv_data()
    for p in d.pct.values():   # cópia quase exata de passes90, que já pesa no volante
        if "prog_passes90" in p["m"]:
            p["m"]["sca_open90"] = p["m"]["passes90"] + 0.1
    test_keys = [k for k in d.y if k[2] == 2025]
    next_keys = [k for k in d.y if k[2] == 2026]
    r = weights.adv_test(d, {"dm": {"passes90": 1.0}}, test_keys, next_keys)["dm"]
    assert r["quase_iguais"].get("sca_open90") == "passes90" and "sca_open90" not in r["entram"]


def test_age_trend_by_band_and_fallback():
    from moneyball import calibrate as cal
    st = {}
    for i in range(40):   # jovens (19-20) que melhoram 20% de um ano para o outro, na mesma liga
        st[i] = {("71", 2024): {"minutes": 2000, "age": 19, "m": {"goals90": 0.30}},
                 ("71", 2025): {"minutes": 2000, "age": 20, "m": {"goals90": 0.36}}}
    for i in range(40, 80):   # veteranos (31+) que caem 10%
        st[i] = {("71", 2024): {"minutes": 2000, "age": 32, "m": {"goals90": 0.30}},
                 ("71", 2025): {"minutes": 2000, "age": 33, "m": {"goals90": 0.27}}}
    tr = cal.age_trend(st)
    assert abs(tr[("goals90", cal.age_band(19))] - math.log(1.2)) < 1e-9
    assert abs(tr[("goals90", cal.age_band(32))] - math.log(0.9)) < 1e-9
    mid = tr[("goals90", cal.age_band(25))]   # faixa sem pares: média da métrica
    assert abs(mid - (math.log(1.2) + math.log(0.9)) / 2) < 1e-9


def test_level_sigma_roundtrip():
    from moneyball import level
    for s in (3.0, 25.0, 50.0, 87.5, 99.1):
        assert abs(level.to_score(level.sigma(s)) - s) < 0.06
    assert level.sigma(100) == level.sigma(99.95) and level.band(19) == 1 and level.band(40) == 7

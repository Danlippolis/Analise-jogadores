"""Faixa de incerteza do score da temporada e do nível.

O intervalo de 80% sai do erro de previsão t → t+1, por faixa de minutos, só com quem ficou na mesma liga
(quem troca mistura mudança de liga com o erro). A meia-largura é o percentil 80 de |score_t − score_t+1|.
Ela cresce quando a confiabilidade cai (mais puxada para a média) e, na régua mundo, com a incerteza do
ajuste de liga: a faixa de 5% do prior Opta e o γ provisório, tratado com erro padrão 1.

A cobertura é medida na janela mais recente, que não entra no ajuste da meia-largura.
"""
from __future__ import annotations

import json
import logging
import math

from psycopg.types.json import Jsonb

log = logging.getLogger(__name__)

BANDS = ((0, 450, "300-449"), (450, 900, "450-899"), (900, 1800, "900-1799"), (1800, 10**9, "1800+"))
Z80 = 1.2816
PRIOR_BAND = 0.05
GAMMA_SE = 1.0          # γ ainda é provisório; o passo da tabela de sensibilidade é 1
K_LOGIT = 1.7017
MIN_PAIRS = 30
FALLBACK = {"season": 30.0, "level": 18.0}


def band_of(minutes: float) -> str:
    m = float(minutes or 0)
    for lo, hi, name in BANDS:
        if lo <= m < hi:
            return name
    return BANDS[-1][2]


def percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    xs = sorted(values)
    i = min(len(xs) - 1, max(0, math.ceil(q * len(xs)) - 1))
    return xs[i]


def half_widths(pairs: list[tuple[float, float]], fallback: float) -> dict[str, float]:
    """pairs: (minutos em t, |score_t − score_t+1|)."""
    by: dict[str, list[float]] = {name: [] for _, _, name in BANDS}
    for mins, delta in pairs:
        by[band_of(mins)].append(abs(delta))
    out = {}
    pooled = [d for ds in by.values() for d in ds]
    base = percentile(pooled, 0.8) or fallback
    for name, ds in by.items():
        out[name] = round(percentile(ds, 0.8), 1) if len(ds) >= MIN_PAIRS else round(base, 1)
    return out


def pull_factor(reliability: float | None) -> float:
    if reliability is None:
        return 1.0
    return 1.0 + max(0.0, 0.70 - float(reliability))


def league_points(score: float | None, prior: float, gamma: float) -> float:
    """Meia-largura extra, em pontos, da incerteza de γ e do prior na régua mundo."""
    if score is None or prior <= 0:
        return 0.0
    se_sigma = math.sqrt((float(gamma) * PRIOR_BAND) ** 2 + (GAMMA_SE * math.log(prior)) ** 2)
    s = min(99.5, max(0.5, float(score)))
    deriv = K_LOGIT * s * (100 - s) / 100
    return Z80 * se_sigma * deriv


def widen(base: float, reliability: float | None, score: float | None, prior: float, gamma: float, world: bool) -> float:
    hw = float(base) * pull_factor(reliability)
    if world:
        extra = league_points(score, prior, gamma)
        hw = math.sqrt(hw * hw + extra * extra)
    return round(hw, 1)


def _pairs(rows, stayed_only=True):
    """rows: (player, season, comp, minutes, score)."""
    by = {}
    for pid, season, comp, mins, score in rows:
        if score is None:
            continue
        by.setdefault(pid, {})[season] = (comp, mins, float(score))
    out = []
    for seasons in by.values():
        for season, (comp, mins, score) in seasons.items():
            nxt = seasons.get(season + 1)
            if not nxt:
                continue
            if stayed_only and nxt[0] != comp:
                continue
            out.append((season, mins, abs(score - nxt[2]), score, nxt[2]))
    return out


def _coverage(pairs, widths, reliability_of, prior_of, gamma, world) -> dict:
    if not pairs:
        return {"n": 0}
    hit = 0
    for season, mins, delta, score, _nxt in pairs:
        base = widths.get(band_of(mins), FALLBACK["level"])
        hw = widen(base, reliability_of(season, mins), score, prior_of, gamma, world)
        if delta <= hw:
            hit += 1
    return {"n": len(pairs), "cobertura": round(hit / len(pairs), 3)}


def compute(conn) -> dict:
    gamma_row = conn.execute("SELECT value FROM etl.setting WHERE key = 'league_shift_gamma'").fetchone()
    gamma = max(0.0, float(gamma_row[0])) if gamma_row else 2.0
    prior = {cid: float(p) for cid, p in conn.execute(
        """SELECT cl.competition_id, coalesce(cs.strength_prior, cl.strength, 1)
           FROM mart.competition_level cl
           LEFT JOIN core.external_id x ON x.source = 'api_football' AND x.entity = 'competition'
                                       AND x.internal_id = cl.competition_id
           LEFT JOIN mart.competition_strength cs ON cs.source = x.source AND cs.external_id = x.external_id""")}

    season_rows = conn.execute(
        """SELECT player_id, season, main_competition_id, minutes, score_adj::float, reliability::float
           FROM mart.player_season_score
           WHERE minutes >= 300 AND score_adj IS NOT NULL AND position_group NOT IN ('gk', 'GK')""").fetchall()
    level_rows = conn.execute(
        """SELECT player_id, season, competition_id, minutes_role, score_adj::float, role
           FROM mart.player_level WHERE minutes_role >= 300 AND score_adj IS NOT NULL""").fetchall()

    season_pairs = _pairs([(r[0], r[1], r[2], r[3], r[4]) for r in season_rows])
    # nível: uma linha por jogador, temporada e função; a competição entra na chave do par
    level_pairs_raw = []
    level_by = {}
    for pid, season, comp, mins, score, role in level_rows:
        level_by.setdefault((pid, role), {})[season] = (comp, mins, float(score))
    for seasons in level_by.values():
        for season, (comp, mins, score) in seasons.items():
            nxt = seasons.get(season + 1)
            if nxt and nxt[0] == comp:
                level_pairs_raw.append((season, mins, abs(score - nxt[2]), score, nxt[2]))

    last = max((p[0] for p in season_pairs), default=None)
    season_fit = [p for p in season_pairs if last is None or p[0] < last]
    level_fit = [p for p in level_pairs_raw if last is None or p[0] < last]
    season_hw = half_widths([(p[1], p[2]) for p in season_fit], FALLBACK["season"])
    level_hw = half_widths([(p[1], p[2]) for p in level_fit], FALLBACK["level"])

    rel = {(r[0], r[1]): r[5] for r in season_rows}
    # cobertura na última janela, régua mundo, com a meia-largura já alargada
    season_test = [p for p in season_pairs if p[0] == last]
    level_test = [p for p in level_pairs_raw if p[0] == last]

    def season_cov():
        # prior médio 1 na validação agregada; o alargamento por liga entra jogador a jogador na exportação
        hit = n = 0
        by = {}
        for pid, season, comp, mins, score, reliability in season_rows:
            by.setdefault(pid, {})[season] = (comp, mins, score, reliability)
        for pid, seasons in by.items():
            cur = seasons.get(last) if last else None
            nxt = seasons.get(last + 1) if last else None
            if not cur or not nxt or cur[0] != nxt[0] or cur[2] is None or nxt[2] is None:
                continue
            hw = widen(season_hw[band_of(cur[1])], cur[3], cur[2], prior.get(cur[0], 1.0), gamma, True)
            n += 1
            hit += abs(cur[2] - nxt[2]) <= hw
        return {"n": n, "cobertura": round(hit / n, 3) if n else None}

    def level_cov():
        hit = n = 0
        for key, seasons in level_by.items():
            cur = seasons.get(last) if last else None
            nxt = seasons.get(last + 1) if last else None
            if not cur or not nxt or cur[0] != nxt[0]:
                continue
            hw = widen(level_hw[band_of(cur[1])], rel.get((key[0], last)), cur[2], prior.get(cur[0], 1.0), gamma, True)
            n += 1
            hit += abs(cur[2] - nxt[2]) <= hw
        return {"n": n, "cobertura": round(hit / n, 3) if n else None}

    info = {
        "nivel_alvo": 0.8,
        "janela_teste": None if last is None else last + 1,
        "season_hw": season_hw,
        "level_hw": level_hw,
        "cobertura_temporada": season_cov(),
        "cobertura_nivel": level_cov(),
        "gamma": gamma,
        "nota": "Intervalo de 80% pelo erro t→t+1 de quem ficou na liga. A última janela só valida.",
    }

    # grava a meia-largura mundo de cada linha; liga e país usam a mesma base, sem o termo de liga
    season_out = []
    for pid, season, comp, mins, score, reliability in season_rows:
        base = season_hw[band_of(mins)]
        season_out.append((pid, comp, season,
                           widen(base, reliability, score, 1.0, gamma, False),
                           widen(base, reliability, score, prior.get(comp, 1.0), gamma, True)))
    level_out = []
    for pid, season, comp, mins, score, role in level_rows:
        base = level_hw[band_of(mins)]
        reliability = rel.get((pid, season))
        level_out.append((pid, comp, season, role,
                          widen(base, reliability, score, 1.0, gamma, False),
                          widen(base, reliability, score, prior.get(comp, 1.0), gamma, True)))

    with conn.transaction():
        conn.execute("DELETE FROM mart.player_uncertainty")
        with conn.cursor() as cur:
            cur.executemany(
                """INSERT INTO mart.player_uncertainty
                   (player_id, competition_id, season, role, season_hw, season_hw_world, level_hw, level_hw_world)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                [(pid, comp, season, "", sh, sw, None, None) for pid, comp, season, sh, sw in season_out]
                + [(pid, comp, season, role, None, None, lh, lw) for pid, comp, season, role, lh, lw in level_out])
        conn.execute("""INSERT INTO etl.setting (key, value, note) VALUES ('uncertainty_fit', %s,
                            'faixa de 80 por cento do score e do nível, calibrada no erro t para t+1')
                        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value""", (json.dumps(info),))
        conn.execute("DELETE FROM mart.predictive_check WHERE check_key = 'intervalo'")
        cov = info["cobertura_nivel"].get("cobertura")
        conn.execute(
            """INSERT INTO mart.predictive_check (check_key, label, n, value, baseline, baseline_label, extra)
               VALUES ('intervalo', 'Cobertura do intervalo de 80 por cento do nível, janela seguinte', %s, %s, 0.8,
                       'Cobertura nominal', %s)""",
            (info["cobertura_nivel"].get("n") or 0, cov, Jsonb(info)))
    log.info("intervalo: %s", json.dumps(info))
    return info

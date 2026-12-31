"""Componente de construção para volante e meia central.

Passes progressivos e xG na construção, por 90 dos jogos com PitchAPI. Inversões não entram: a carga
não guarda esse campo. O xG na construção mede também o ataque do time, por isso o componente só
substituiria parte do peso de passes90, com peso limitado.

O padrão fica desligado (`build_up_weight` = 0). A avaliação de estabilidade e de previsão é gravada
em predictive. O peso só entra no score se alguém ligar o parâmetro e a avaliação passar.
"""
from __future__ import annotations

import json
import logging

import psycopg
from psycopg.types.json import Jsonb

from .weights import Data, pearson, role_stability, role_team_corr

log = logging.getLogger(__name__)

ROLES = ("dm", "b2b")
SHARE = 0.35          # parte do peso de passes90 que o componente poderia tomar
MIN_PAIRS = 30


def _component(metrics: dict) -> float | None:
    vals = [metrics[m] for m in ("prog_passes90", "xg_buildup90") if m in metrics]
    return sum(vals) / len(vals) if len(vals) == 2 else None


def evaluate(conn: psycopg.Connection) -> dict:
    weight = float((conn.execute("SELECT value FROM etl.setting WHERE key = 'build_up_weight'").fetchone() or ["0"])[0])
    data = Data(conn)
    roles = {}
    for role in ROLES:
        weights = {m: float(w) for m, w in conn.execute(
            "SELECT metric, weight FROM mart.profile_weight WHERE profile = %s AND weight > 0", (role,))}
        if not weights:
            continue
        # estabilidade do componente e de passes90, percentil/pontos da própria liga
        pairs_c, pairs_p = [], []
        by = {}
        for (pid, comp, season), p in data.pct.items():
            if p["role"] != role:
                continue
            by.setdefault(pid, {})[season] = p["m"]
        xs_c, ys_c, xs_p, ys_p = [], [], [], []
        for seasons in by.values():
            for season, metrics in seasons.items():
                nxt = seasons.get(season + 1)
                if not nxt:
                    continue
                c0, c1 = _component(metrics), _component(nxt)
                if c0 is not None and c1 is not None:
                    xs_c.append(c0)
                    ys_c.append(c1)
                if "passes90" in metrics and "passes90" in nxt:
                    xs_p.append(metrics["passes90"])
                    ys_p.append(nxt["passes90"])
        stab_c = pearson(xs_c, ys_c)
        stab_p = pearson(xs_p, ys_p)
        base_s, n_s = role_stability(data, role, weights)
        # previsão: troca SHARE do peso de passes90 pelo componente, só nos jogadores que têm as duas métricas
        trial = dict(weights)
        moved = trial.get("passes90", 0) * SHARE
        if moved:
            trial["passes90"] = trial.get("passes90", 0) - moved
        seasons = sorted({s for _, s in data.complete})
        test = seasons[-2] if len(seasons) >= 2 else (seasons[-1] if seasons else None)
        keys = [k for k in data.y_xg if test and k[2] == test] or [k for k in data.y if test and k[2] == test]
        # o score de time usa os pontos já gravados; sem a métrica composta no mart, a previsão do componente
        # fica de fora e a decisão usa estabilidade contra passes90
        base_c, n_teams = role_team_corr(data, role, weights, keys, data.y_xg or data.y)
        roles[role] = {
            "pares_componente": len(xs_c),
            "estabilidade_componente": None if stab_c is None else round(stab_c, 3),
            "estabilidade_passes": None if stab_p is None else round(stab_p, 3),
            "estabilidade_score": None if base_s is None else round(base_s, 3),
            "pares_score": n_s,
            "times": n_teams,
            "correlacao_time": None if base_c is None else round(base_c, 3),
            "temporada_teste": test,
        }
    passed = all(
        r["pares_componente"] >= MIN_PAIRS
        and r["estabilidade_componente"] is not None and r["estabilidade_passes"] is not None
        and r["estabilidade_componente"] >= r["estabilidade_passes"]
        for r in roles.values()
    ) if roles else False
    applied = bool(weight > 0 and passed)
    info = {
        "ligado": applied,
        "peso": weight,
        "passou": passed,
        "parte_de_passes": SHARE,
        "motivo": ("Componente estável o bastante e parâmetro ligado." if applied else
                   "Desligado: o componente não ficou mais estável que passes90, ou o parâmetro está em 0. "
                   "Inversões não estão na carga. xG na construção também mede o time."),
        "funcoes": roles,
    }
    with conn.transaction():
        conn.execute("DELETE FROM mart.predictive_check WHERE check_key = 'construcao'")
        conn.execute(
            """INSERT INTO mart.predictive_check (check_key, label, n, value, baseline, baseline_label, extra)
               VALUES ('construcao', 'Construção (passes progressivos e xG na construção) em volante e meia central',
                       %s, %s, NULL, NULL, %s)""",
            (sum(r["pares_componente"] for r in roles.values()), 1.0 if applied else 0.0, Jsonb(info)))
        conn.execute("""INSERT INTO etl.setting (key, value, note) VALUES ('build_up_fit', %s,
                            'avaliação do componente de construção; não liga o peso sozinho')
                        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value""",
                     (json.dumps(info, ensure_ascii=False),))
    log.info("construção: %s", info["motivo"])
    return info
